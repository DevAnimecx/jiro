"""Execute a parsed web query and return typed facts with sources.

The executor runs one or more engine searches, merges and filters the results
by domain, freshness and the trust graph, optionally fetches the top pages, and
feeds the survivors into the existing packet builder for sentence-level claim
extraction. Every fact keeps the URL that supports it.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlsplit, urlunsplit

from jiro.extract import scrape_url
from jiro.log import get_logger
from jiro.models import SearchRequest
from jiro.parametric.packet import build_packet
from jiro.query.config import WebQueryConfig
from jiro.query.errors import WebQueryDisabledError
from jiro.query.parser import parse
from jiro.query.planner import plan_query
from jiro.query.schema import (
    Fact,
    QueryPlan,
    SourceRef,
    WebQueryResult,
    WebQuerySpec,
)

log = get_logger("jiro.query.executor")

_RELATIVE = re.compile(
    r"(\d+)\s*(second|minute|hour|day|week|month|year)s?\s+ago", re.I)
_DATE_FORMATS = (
    "%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y",
    "%Y/%m/%d", "%m/%d/%Y", "%d-%m-%Y",
)


def _compare(left: float, operator: str, right: float) -> bool:
    if operator == "=":
        return left == right
    if operator == "!=":
        return left != right
    if operator == "<":
        return left < right
    if operator == "<=":
        return left <= right
    if operator == ">":
        return left > right
    if operator == ">=":
        return left >= right
    return False


def _host(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    host = (urlsplit(raw).hostname or "").strip().lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def _normalize_url(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    host = (parts.hostname or "").lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower() or "https", host, path,
                       parts.query, ""))


def _domain_matches(host: str, pattern: str) -> bool:
    target = _host(pattern)
    if not host or not target:
        return False
    return host == target or host.endswith("." + target)


def _as_dict(item: Any) -> Dict[str, Any]:
    if hasattr(item, "model_dump"):
        return item.model_dump()
    if isinstance(item, dict):
        return dict(item)
    return dict(getattr(item, "__dict__", {}) or {})


@dataclass
class _Candidate:
    url: str
    position: int
    title: str = ""
    snippet: str = ""
    date: str = ""
    engines: Set[str] = field(default_factory=set)
    raw: Dict[str, Any] = field(default_factory=dict)
    trust: Optional[float] = None
    trust_known: bool = False
    age_days: Optional[float] = None


class WebQueryExecutor:
    """Transport-free query executor. Give it an orchestrator and a trust store."""

    def __init__(
        self,
        settings: Any,
        orchestrator: Any,
        *,
        scraper: Any = None,
        trust: Any = None,
        config: Optional[WebQueryConfig] = None,
        clock=time.time,
    ) -> None:
        self._settings = settings
        self._orchestrator = orchestrator
        self._scraper = scraper
        self._trust = trust
        self._config = config or WebQueryConfig.from_settings(settings)
        self._clock = clock

    @property
    def config(self) -> WebQueryConfig:
        return self._config

    async def run(
        self, query: Any, *, owner_key_id: Optional[str] = None,
    ) -> WebQueryResult:
        started = time.perf_counter()
        if not self._config.enabled:
            raise WebQueryDisabledError("web_query is disabled by configuration")
        spec = query if isinstance(query, WebQuerySpec) else parse(str(query))
        plan = plan_query(spec, self._config)

        candidates, errors = await self._search(plan)
        excluded = {"domain": 0, "freshness": 0, "undated": 0, "trust": 0}
        filtered = await self._filter(candidates, spec, plan, excluded,
                                      owner_key_id=owner_key_id)

        pages, fetch_failures = await self._fetch_pages(filtered, plan.fetch_top)
        packet = build_packet(
            spec.topic, [candidate.raw for candidate in filtered], pages,
            max_tokens=plan.max_tokens)

        facts = self._build_facts(spec, plan, packet, filtered)
        facts = self._sort_facts(facts, spec)
        facts = facts[:plan.limit]
        trust_recorded = await self._record_trust(
            facts, spec.topic, owner_key_id=owner_key_id)
        sources = self._collect_sources(facts, packet)
        confidence = round(
            sum(fact.confidence for fact in facts) / len(facts), 3
        ) if facts else 0.0

        gaps: List[str] = []
        if not candidates:
            gaps.append("no_results")
        elif not filtered:
            gaps.append("all_results_filtered")
        if excluded["undated"]:
            gaps.append("undated_results_excluded")
        if excluded["trust"]:
            gaps.append("trust_filtered")
        if fetch_failures:
            gaps.append("fetch_failed")
        if not facts and filtered:
            gaps.append("no_extractable_facts")

        engines = sorted({
            engine for candidate in candidates for engine in candidate.engines
            if engine
        })
        return WebQueryResult(
            sql=spec.sql,
            query=spec.topic,
            facts=facts,
            sources=sources,
            confidence=confidence,
            plan=plan,
            diagnostics={
                "search_calls": len(plan.calls),
                "search_errors": errors[:5],
                "results": len(candidates),
                "after_filters": len(filtered),
                "excluded": excluded,
                "facts": len(facts),
                "fetched_pages": len(pages),
                "fetch_failures": fetch_failures,
                "engines": engines,
                "trust_recorded": trust_recorded,
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            },
            gaps=gaps,
        )

    # ------------------------------------------------------------------ search

    async def _search(
        self, plan: QueryPlan,
    ) -> Tuple[List[_Candidate], List[Dict[str, Any]]]:
        async def one(call: Any) -> Any:
            request = SearchRequest(
                q=call.query,
                engine=call.engine,
                num=plan.num,
                time_range=plan.time_range,
                include_domains=plan.include_domains or None,
                exclude_domains=plan.exclude_domains or None,
                parallel=plan.parallel,
                num_engines=plan.num_engines,
            )
            # ``parallel`` is a request-level hint, not something
            # ``orchestrator.search`` acts on. Use the explicit fan-out entry
            # point when the plan asks for it, and keep the plain call for
            # single-engine plans and test doubles.
            if plan.parallel and hasattr(self._orchestrator, "search_parallel"):
                return await self._orchestrator.search_parallel(
                    request, num_engines=plan.num_engines)
            return await self._orchestrator.search(request)

        responses = await asyncio.gather(
            *(one(call) for call in plan.calls), return_exceptions=True)

        merged: Dict[str, _Candidate] = {}
        errors: List[Dict[str, Any]] = []
        for call, response in zip(plan.calls, responses):
            if isinstance(response, BaseException):
                errors.append({
                    "engine": call.engine,
                    "error": type(response).__name__,
                    "message": str(response)[:240],
                })
                continue
            metadata = getattr(response, "search_metadata", None) or {}
            engine = str(metadata.get("engine") or call.engine or "")
            queried = [
                str(name) for name in metadata.get("engines_queried") or []
                if str(name)
            ]
            engines = queried or ([engine] if engine else [])
            for item in getattr(response, "organic_results", None) or []:
                data = _as_dict(item)
                url = str(data.get("link") or "").strip()
                if not url.startswith(("http://", "https://")):
                    continue
                key = _normalize_url(url)
                position = int(data.get("position") or 999)
                current = merged.get(key)
                if current is None:
                    merged[key] = _Candidate(
                        url=url, position=position,
                        title=str(data.get("title") or ""),
                        snippet=str(data.get("snippet") or ""),
                        date=str(data.get("date") or ""),
                        engines=set(engines),
                        raw={**data, "link": url,
                             "source": data.get("source") or engine},
                    )
                    continue
                current.position = min(current.position, position)
                current.engines.update(engines)
                if len(str(data.get("snippet") or "")) > len(current.snippet):
                    current.snippet = str(data.get("snippet") or "")
                    current.raw["snippet"] = current.snippet
                if not current.date and data.get("date"):
                    current.date = str(data.get("date") or "")
                    current.raw["date"] = current.date
        candidates = sorted(merged.values(), key=lambda c: c.position)
        return candidates, errors

    # ------------------------------------------------------------------ filter

    async def _filter(
        self,
        candidates: Sequence[_Candidate],
        spec: WebQuerySpec,
        plan: QueryPlan,
        excluded: Dict[str, int],
        *,
        owner_key_id: Optional[str],
    ) -> List[_Candidate]:
        now = datetime.fromtimestamp(self._clock(), tz=timezone.utc)
        include = plan.include_domains
        exclude = plan.exclude_domains
        freshness = spec.freshness_bound
        trust_bound = spec.trust_bound

        kept: List[_Candidate] = []
        for candidate in candidates:
            host = _host(candidate.url)
            if include and not any(_domain_matches(host, p) for p in include):
                excluded["domain"] += 1
                continue
            if exclude and any(_domain_matches(host, p) for p in exclude):
                excluded["domain"] += 1
                continue
            candidate.age_days = self._age_days(candidate.date, now)
            if freshness is not None:
                if candidate.age_days is None:
                    excluded["undated"] += 1
                    continue
                if not _compare(candidate.age_days, freshness[0], freshness[1]):
                    excluded["freshness"] += 1
                    continue
            kept.append(candidate)

        if trust_bound is not None:
            hosts = sorted({_host(candidate.url) for candidate in kept})
            scores = await self._trust_scores(hosts, owner_key_id)
            trusted: List[_Candidate] = []
            for candidate in kept:
                host = _host(candidate.url)
                score = scores.get(host)
                if score is not None:
                    candidate.trust = float(score.score)
                    candidate.trust_known = bool(score.known)
                else:
                    candidate.trust = 0.5
                    candidate.trust_known = False
                if not _compare(candidate.trust, trust_bound[0], trust_bound[1]):
                    excluded["trust"] += 1
                    continue
                trusted.append(candidate)
            kept = trusted
        else:
            hosts = sorted({_host(candidate.url) for candidate in kept})
            scores = await self._trust_scores(hosts, owner_key_id)
            for candidate in kept:
                score = scores.get(_host(candidate.url))
                if score is not None:
                    candidate.trust = float(score.score)
                    candidate.trust_known = bool(score.known)
        return kept

    async def _trust_scores(
        self, hosts: Iterable[str], owner_key_id: Optional[str],
    ) -> Dict[str, Any]:
        unique = [host for host in dict.fromkeys(hosts) if host]
        if self._trust is None or not unique:
            return {}

        async def one(host: str) -> Tuple[str, Any]:
            try:
                return host, await self._trust.get(
                    host, owner_key_id=owner_key_id)
            except Exception as exc:  # trust is a filter, never a hard failure
                log.warning("trust lookup failed", extra={
                    "domain": host, "error": str(exc)[:200]})
                return host, None

        pairs = await asyncio.gather(*(one(host) for host in unique))
        return {host: score for host, score in pairs if score is not None}

    async def _record_trust(
        self, facts: List[Fact], topic: str, *,
        owner_key_id: Optional[str],
    ) -> int:
        """Feed this query's evidence into the trust graph.

        Recording is best-effort: a trust write must never turn a successful
        query into a failed one. Only engines that expose ``record_query``
        participate, so a plain read-only store stays read-only.
        """
        if not self._config.record_trust or not facts or self._trust is None:
            return 0
        recorder = getattr(self._trust, "record_query", None)
        if recorder is None:
            return 0
        try:
            report = await recorder(
                facts, topic, owner_key_id=owner_key_id,
                now=self._clock())
        except Exception as exc:
            log.warning("trust recording failed", extra={
                "error": str(exc)[:240]})
            return 0
        return int(getattr(report, "recorded", 0) or 0)

    def _age_days(
        self, value: str, now: datetime,
    ) -> Optional[float]:
        published = self._parse_date(value, now)
        if published is None:
            return None
        return round(max(0.0, (now - published).total_seconds() / 86400.0), 4)

    def _parse_date(self, value: str, now: datetime) -> Optional[datetime]:
        raw = (value or "").strip()
        if not raw:
            return None
        match = _RELATIVE.search(raw)
        if match:
            amount = int(match.group(1))
            unit = match.group(2).lower()
            seconds = {
                "second": 1, "minute": 60, "hour": 3600,
                "day": 86400, "week": 604800, "month": 2592000,
                "year": 31536000,
            }[unit]
            return now - timedelta(seconds=amount * seconds)
        lowered = raw.lower()
        if lowered in ("today", "just now", "now"):
            return now
        if lowered == "yesterday":
            return now - timedelta(days=1)
        iso = raw.replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(iso)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        except ValueError:
            pass
        try:
            parsed = parsedate_to_datetime(raw)
            if parsed is not None:
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return parsed.astimezone(timezone.utc)
        except (TypeError, ValueError, OverflowError):
            pass
        for fmt in _DATE_FORMATS:
            try:
                return datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
            except ValueError:
                continue
        return None

    # ------------------------------------------------------------------ fetch

    async def _fetch_pages(
        self, candidates: Sequence[_Candidate], limit: int,
    ) -> Tuple[List[Dict[str, Any]], int]:
        if self._scraper is None or limit <= 0:
            return [], 0
        urls = [candidate.url for candidate in candidates[:limit]]

        async def one(url: str) -> Optional[Dict[str, Any]]:
            try:
                data = await scrape_url(
                    url, self._scraper, fmt="markdown", include_metadata=True)
            except Exception as exc:
                log.info("web_query fetch failed", extra={
                    "url": url, "error": str(exc)[:200]})
                return None
            content = str(data.get("content") or "")
            if not content.strip():
                return None
            status = data.get("status_code")
            if status is not None:
                try:
                    status = int(status)
                except (TypeError, ValueError):
                    status = None
            if status is not None and status >= 400:
                # A block page is not evidence. Keep the snippet fallback.
                return None
            metadata = data.get("metadata") or {}
            return {
                "url": url,
                "title": str(data.get("title") or metadata.get("title") or ""),
                "content": content,
                "status_code": data.get("status_code"),
                "fetched_at": datetime.now(timezone.utc).isoformat(),
                "content_hash": hashlib.sha256(
                    content.encode("utf-8")).hexdigest(),
            }

        pages = await asyncio.gather(*(one(url) for url in urls))
        good = [page for page in pages if page is not None]
        return good, len(pages) - len(good)

    # ------------------------------------------------------------------- facts

    def _build_facts(
        self,
        spec: WebQuerySpec,
        plan: QueryPlan,
        packet: Dict[str, Any],
        filtered: Sequence[_Candidate],
    ) -> List[Fact]:
        sources_by_id = {
            str(source.get("id")): source
            for source in packet.get("sources") or []
        }
        by_url = {_normalize_url(candidate.url): candidate
                  for candidate in filtered}
        facts: List[Fact] = []
        for index, claim in enumerate(packet.get("claims") or [], start=1):
            source_ids = [str(sid) for sid in claim.get("source_ids") or []
                          if str(sid) in sources_by_id]
            if not source_ids:
                continue
            urls = [str(sources_by_id[sid].get("url") or "")
                    for sid in source_ids]
            primary = urls[0] if urls else ""
            candidate = by_url.get(_normalize_url(primary))
            confidence = self._confidence(
                claim.get("score"), candidate,
                source_count=len(source_ids),
                tainted=bool(claim.get("taint")))
            facts.append(Fact(
                id=f"f{index}",
                text=str(claim.get("text") or "").strip(),
                kind=str(claim.get("kind") or "fact"),
                source_ids=source_ids,
                sources=[url for url in urls if url],
                confidence=confidence,
                trust=candidate.trust if candidate else None,
                trust_known=candidate.trust_known if candidate else False,
                freshness_days=candidate.age_days if candidate else None,
                domain=_host(primary),
                engine=", ".join(sorted(candidate.engines)) if candidate else "",
                url=primary,
                title=candidate.title if candidate else "",
                snippet=candidate.snippet if candidate else "",
                observed_at=(str(candidate.raw.get("date") or "") or None)
                if candidate else None,
            ))
        if facts:
            return facts

        # No snippet produced a claim: still return one sourced fact per result
        # rather than an empty answer.
        for index, candidate in enumerate(filtered[:plan.limit], start=1):
            text = " — ".join(part for part in (
                candidate.title.strip(), candidate.snippet.strip()) if part)
            facts.append(Fact(
                id=f"f{index}",
                text=text or candidate.url,
                kind="result",
                source_ids=[f"r{index}"],
                sources=[candidate.url],
                confidence=self._confidence(
                    None, candidate, source_count=1, tainted=False),
                trust=candidate.trust,
                trust_known=candidate.trust_known,
                freshness_days=candidate.age_days,
                domain=_host(candidate.url),
                engine=", ".join(sorted(candidate.engines)),
                url=candidate.url,
                title=candidate.title,
                snippet=candidate.snippet,
                observed_at=str(candidate.raw.get("date") or "") or None,
            ))
        return facts

    def _confidence(
        self, claim_score: Any, candidate: Optional[_Candidate], *,
        source_count: int, tainted: bool,
    ) -> float:
        try:
            raw_score = float(claim_score or 0.0)
        except (TypeError, ValueError):
            raw_score = 0.0
        claim = min(1.0, max(0.0, raw_score / 5.0))
        rank = (
            1.0 - min(1.0, max(0, candidate.position - 1) / 10.0)
            if candidate else 0.5
        )
        trust = candidate.trust if candidate and candidate.trust is not None else 0.5
        fresh = (
            math.exp(-candidate.age_days / 30.0)
            if candidate and candidate.age_days is not None else 0.4
        )
        support = min(1.0, 0.5 + 0.25 * max(0, source_count - 1))
        value = (0.35 * claim + 0.25 * rank + 0.20 * trust
                 + 0.10 * fresh + 0.10 * support)
        if tainted:
            value -= 0.1
        return round(max(0.0, min(1.0, value)), 3)

    def _sort_facts(
        self, facts: List[Fact], spec: WebQuerySpec,
    ) -> List[Fact]:
        if spec.order_by == "confidence":
            return sorted(
                facts, key=lambda fact: fact.confidence,
                reverse=spec.descending)
        if spec.order_by == "trust":
            return sorted(
                facts, key=lambda fact: (
                    fact.trust if fact.trust is not None else 0.5),
                reverse=spec.descending)
        if spec.order_by == "freshness":
            # DESC means freshest first, i.e. the smallest age first. Undated
            # facts sort last in both directions.
            if spec.descending:
                return sorted(
                    facts,
                    key=lambda fact: (
                        fact.freshness_days is None,
                        fact.freshness_days if fact.freshness_days is not None
                        else 0.0),
                )
            return sorted(
                facts,
                key=lambda fact: (
                    fact.freshness_days is None,
                    -(fact.freshness_days
                      if fact.freshness_days is not None else 0.0)),
            )
        return list(facts) if spec.descending else list(reversed(facts))

    def _collect_sources(
        self, facts: Sequence[Fact], packet: Dict[str, Any],
    ) -> List[SourceRef]:
        packet_sources = {
            str(source.get("id")): source
            for source in packet.get("sources") or []
        }
        seen: Set[str] = set()
        sources: List[SourceRef] = []
        for fact in facts:
            for sid in fact.source_ids:
                if sid in seen:
                    continue
                seen.add(sid)
                source = packet_sources.get(sid)
                if source is not None:
                    sources.append(SourceRef(
                        id=sid,
                        url=str(source.get("url") or ""),
                        domain=str(source.get("domain") or ""),
                        title=str(source.get("title") or ""),
                        engine=str(source.get("engine") or ""),
                        trust=fact.trust,
                        trust_known=fact.trust_known,
                        freshness_days=fact.freshness_days,
                    ))
                    continue
                # Synthetic source created for a fallback fact.
                url = fact.sources[0] if fact.sources else ""
                if not url:
                    continue
                sources.append(SourceRef(
                    id=sid, url=url, domain=fact.domain,
                    title="", engine=fact.engine,
                    trust=fact.trust, trust_known=fact.trust_known,
                    freshness_days=fact.freshness_days,
                ))
        return sources


__all__ = ["WebQueryExecutor"]
