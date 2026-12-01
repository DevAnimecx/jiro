"""The ``jiro agent`` pipeline.

One question in, one cited report out:

    recall -> discover -> plan -> search -> fetch -> extract -> validate
           -> synthesise -> save -> remember -> update trust

Every stage works without a model. With one configured, the model chooses
entities from real search results and writes the prose answer; it never
supplies a citation the run did not fetch.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from jiro.agent.extract import (
    distinct_domains,
    find_value,
    quoted_entities,
    subject_from_question,
    value_key,
)
from jiro.agent.planner import Plan, build_plan, parse_json
from jiro.agent.types import Cell, Report, Source, Step
from jiro.log import get_logger

log = get_logger("jiro.agent.pipeline")


class AgentError(RuntimeError):
    """A run that cannot produce a report, with a message fit for a CLI."""


@dataclass
class _Group:
    value: str
    sources: List[Source]

    @property
    def domains(self) -> List[str]:
        return distinct_domains([source.domain for source in self.sources])

    @property
    def trust(self) -> float:
        if not self.sources:
            return 0.5
        return sum(source.trust for source in self.sources) / len(self.sources)


class ResearchAgent:
    """Runs the pipeline against injected infrastructure."""

    def __init__(
        self,
        settings: Any,
        *,
        orchestrator: Any,
        fetcher: Any = None,
        llm: Any = None,
        memory: Any = None,
        trust: Any = None,
        owner_key_id: Optional[str] = None,
        engine: str = "auto",
        out_dir: Optional[Path] = None,
        max_concurrency: int = 8,
        clock=time.time,
    ) -> None:
        self.settings = settings
        self.orchestrator = orchestrator
        self.fetcher = fetcher
        self.llm = llm
        self.memory = memory
        self.trust = trust
        self.owner_key_id = owner_key_id
        self.engine = engine or "auto"
        self.out_dir = Path(out_dir or Path.cwd() / "jiro_research")
        self.max_concurrency = max(1, int(max_concurrency))
        self.clock = clock

    # ------------------------------------------------------------------ entry
    async def research(
        self,
        question: str,
        *,
        max_entities: Optional[int] = None,
        results_per_entity: int = 4,
        fetch_top: int = 2,
        use_memory: bool = True,
        use_trust: bool = True,
        save: bool = True,
        fresh: bool = False,
    ) -> Report:
        question = " ".join(str(question or "").split())
        if not question:
            raise AgentError("a question is required")
        started = time.perf_counter()
        steps: List[Step] = []

        if use_memory and not fresh:
            cached = await self._recall(question)
            if cached is not None:
                cached.elapsed_ms = (time.perf_counter() - started) * 1000
                cached.steps.append(Step(
                    name="recall", status="hit",
                    detail="answered from episodic memory",
                    elapsed_ms=cached.elapsed_ms))
                return cached

        # 1. discover -------------------------------------------------------
        stage = time.perf_counter()
        subject = subject_from_question(question)
        discovery: List[Dict[str, Any]] = []
        quoted = quoted_entities(question)
        if len(quoted) < 2:
            try:
                discovery, _ = await self._search(question, num=10)
            except Exception as exc:
                steps.append(self._step(
                    "discover", "error", stage, str(exc)[:300]))
                raise AgentError(
                    f"discovery search failed: {str(exc)[:200]}") from exc
        steps.append(self._step(
            "discover", "ok", stage,
            f"{len(discovery)} candidate results"
            + (f", subject '{subject}'" if subject else "")))

        # 2. plan -----------------------------------------------------------
        stage = time.perf_counter()
        plan = await build_plan(
            question,
            candidates=discovery,
            llm=self.llm,
            limit=max_entities or 5,
            subject=subject,
        )
        steps.append(self._step(
            "plan", "ok" if plan.entities else "empty", stage,
            f"{len(plan.entities)} entities x {len(plan.attributes)} attributes",
            plan.to_dict()))
        if not plan.entities:
            raise AgentError(
                "no entities could be identified; name them in quotes or "
                "configure an LLM for entity extraction")

        report = Report(
            question=question,
            entities=plan.entities,
            attributes=plan.attributes,
            generated_at=self.clock(),
            llm_provider=(getattr(self.llm, "provider_name", "")
                          or "extractive-fallback") if self.llm else "extractive-fallback",
            llm_used=False,
        )

        # 3. fan out --------------------------------------------------------
        stage = time.perf_counter()
        report.sources = await self._collect(
            plan, results_per_entity=results_per_entity)
        steps.append(self._step(
            "search", "ok" if report.sources else "empty", stage,
            f"{len(report.sources)} unique results"))

        stage = time.perf_counter()
        if self.fetcher is not None and report.sources:
            fetched = await self._fetch(
                report.sources, plan, fetch_top=fetch_top)
            steps.append(self._step(
                "fetch", "ok" if fetched else "empty", stage,
                f"{fetched} pages read"))
        else:
            steps.append(self._step(
                "fetch", "skipped", stage, "no fetcher configured"))

        if use_trust and self.trust is not None:
            await self._score_trust(report.sources)

        # 4. extract --------------------------------------------------------
        stage = time.perf_counter()
        alternatives: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        for entity in plan.entities:
            entity_sources = [
                source for source in report.sources if source.entity == entity]
            for attribute in plan.attributes:
                cell, options = self._heuristic_cell(
                    entity, attribute, entity_sources)
                alternatives[(entity, attribute)] = options
                report.cells.append(cell)
        if self.llm is not None and getattr(self.llm, "available", False):
            used = await self._refine_with_llm(report, plan)
            report.llm_used = used
        filled = sum(1 for cell in report.cells if cell.filled)
        steps.append(self._step(
            "extract", "ok" if filled else "empty", stage,
            f"{filled}/{len(report.cells)} cells filled"
            + (", LLM" if report.llm_used else ", deterministic")))

        # 5. validate -------------------------------------------------------
        stage = time.perf_counter()
        for cell in report.cells:
            if not cell.contested:
                continue
            options = alternatives.get((cell.entity, cell.attribute), [])
            report.contradictions.append({
                "entity": cell.entity,
                "attribute": cell.attribute,
                "chosen": cell.value,
                "alternatives": options[:3],
            })
        agreed = sum(1 for cell in report.cells if len(cell.domains) >= 2)
        steps.append(self._step(
            "validate", "ok", stage,
            f"{agreed} cells corroborated, "
            f"{len(report.contradictions)} contested"))

        # 6. synthesise -----------------------------------------------------
        stage = time.perf_counter()
        report.answer = await self._synthesise(report)
        steps.append(self._step(
            "synthesise", "ok" if report.answer else "empty", stage,
            "llm" if report.llm_used else "extractive"))

        # 7. save -----------------------------------------------------------
        stage = time.perf_counter()
        if save:
            from jiro.agent.render import write_report

            report.artifacts = write_report(report, self.out_dir)
            steps.append(self._step(
                "save", "ok", stage, report.artifacts.get("json", "")))

        # 8. remember -------------------------------------------------------
        stage = time.perf_counter()
        if use_memory and self.memory is not None:
            await self._remember(report)
            steps.append(self._step(
                "remember", "ok" if report.memory_id else "skipped", stage,
                report.memory_id or "memory disabled"))

        # 9. trust ----------------------------------------------------------
        stage = time.perf_counter()
        if use_trust and self.trust is not None:
            moved = await self._update_trust(report)
            steps.append(self._step(
                "trust", "ok" if moved else "no-change", stage,
                f"{len(moved)} domains updated"))
        else:
            steps.append(self._step("trust", "skipped", stage, ""))

        report.steps.extend(steps)
        report.elapsed_ms = (time.perf_counter() - started) * 1000
        # Rewrite artifacts so the saved copy includes the steps, memory id and
        # trust updates produced after the first write.
        if save:
            from jiro.agent.render import write_report

            report.artifacts = write_report(report, self.out_dir)
        return report

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _step(name: str, status: str, started: float,
              detail: str = "", data: Optional[Dict[str, Any]] = None) -> Step:
        return Step(
            name=name,
            status=status,
            detail=detail,
            elapsed_ms=(time.perf_counter() - started) * 1000,
            data=data or {},
        )

    async def _search(self, query: str, *, num: int) -> Tuple[List[Dict[str, Any]], str]:
        from jiro.models import SearchRequest

        response = await self.orchestrator.search(SearchRequest(
            q=query, num=max(1, int(num)), engine=self.engine))
        engine = str(response.search_metadata.get("engine") or self.engine)
        items: List[Dict[str, Any]] = []
        for result in response.organic_results:
            link = str(getattr(result, "link", "") or "").strip()
            if not link:
                continue
            items.append({
                "title": str(getattr(result, "title", "") or ""),
                "url": link,
                "snippet": str(getattr(result, "snippet", "") or ""),
                "engine": engine,
            })
        return items, engine

    async def _collect(self, plan: Plan, *, results_per_entity: int) -> List[Source]:
        from jiro.research.urls import domain_of, normalize_url

        semaphore = asyncio.Semaphore(self.max_concurrency)

        async def one(entity: str, query: str) -> List[Dict[str, Any]]:
            async with semaphore:
                try:
                    items, _ = await self._search(query, num=results_per_entity)
                except Exception as exc:
                    log.warning("entity search failed", extra={
                        "entity": entity, "error": str(exc)[:200]})
                    return []
                return items

        outcomes = await asyncio.gather(
            *[one(entity, query) for entity, query in plan.queries],
            return_exceptions=True,
        )

        sources: List[Source] = []
        seen = set()
        next_id = 1
        for (entity, _), outcome in zip(plan.queries, outcomes):
            if isinstance(outcome, BaseException):
                continue
            for item in outcome:
                url = str(item.get("url") or "")
                key = normalize_url(url)
                if not key or key in seen:
                    continue
                seen.add(key)
                sources.append(Source(
                    id=next_id,
                    url=url,
                    title=str(item.get("title") or ""),
                    domain=domain_of(url),
                    engine=str(item.get("engine") or ""),
                    snippet=str(item.get("snippet") or ""),
                    entity=entity,
                ))
                next_id += 1
        return sources

    async def _fetch(self, sources: Sequence[Source], plan: Plan, *,
                     fetch_top: int = 2) -> int:
        semaphore = asyncio.Semaphore(self.max_concurrency)
        targets: List[Source] = []
        per_entity: Dict[str, int] = {}
        for source in sources:
            used = per_entity.get(source.entity, 0)
            if used >= max(0, int(fetch_top)):
                continue
            per_entity[source.entity] = used + 1
            targets.append(source)

        terms = tuple(dict.fromkeys(
            [plan.entities[0] if plan.entities else ""] + list(plan.attributes)))

        async def one(source: Source) -> bool:
            async with semaphore:
                try:
                    outcome = await self.fetcher.fetch(
                        source.url,
                        query_terms=tuple(
                            t for t in (source.entity, *terms) if t))
                except Exception as exc:
                    log.info("fetch failed", extra={
                        "url": source.url, "error": str(exc)[:200]})
                    return False
                if not getattr(outcome, "ok", False):
                    return False
                source.text = str(getattr(outcome, "text", "") or "")
                source.title = str(getattr(outcome, "title", "") or source.title)
                source.fetched = bool(source.text)
                return source.fetched

        results = await asyncio.gather(
            *[one(source) for source in targets], return_exceptions=True)
        return sum(1 for value in results if value is True)

    async def _score_trust(self, sources: Sequence[Source]) -> None:
        if self.trust is None:
            return
        domains = distinct_domains([source.domain for source in sources])
        scores: Dict[str, float] = {}
        for domain in domains:
            try:
                score = await self.trust.get(domain, owner_key_id=self.owner_key_id)
                scores[domain] = float(getattr(score, "score", 0.5))
            except Exception:
                scores[domain] = 0.5
        for source in sources:
            source.trust = scores.get(source.domain, 0.5)

    # ------------------------------------------------------------- extraction
    def _heuristic_cell(
        self, entity: str, attribute: str, sources: Sequence[Source]
    ) -> Tuple[Cell, List[Dict[str, Any]]]:
        if attribute == "summary":
            usable = [source for source in sources if source.excerpt.strip()]
            if not usable:
                return Cell(entity=entity, attribute=attribute), []
            usable.sort(key=lambda source: (source.fetched, len(source.excerpt)),
                        reverse=True)
            source = usable[0]
            value = self._summary_value(source.excerpt, entity)
            if not value:
                return Cell(entity=entity, attribute=attribute), []
            supporting = usable[:3]
            confidence = 0.4 + 0.2 * min(len(supporting), 2) + 0.2 * source.trust
            return Cell(
                entity=entity,
                attribute=attribute,
                value=value,
                confidence=max(0.05, min(0.9, confidence)),
                sources=[item.id for item in supporting],
                domains=distinct_domains([item.domain for item in supporting]),
            ), []

        groups: Dict[str, _Group] = {}
        for source in sources:
            value = find_value(source.excerpt, attribute, entity)
            if not value:
                continue
            group = _matching_group(groups, value)
            if group is None:
                group = _Group(value=value, sources=[])
                groups[value_key(value)] = group
            group.sources.append(source)

        if not groups:
            return Cell(entity=entity, attribute=attribute), []

        ranked = sorted(
            groups.values(),
            key=lambda group: (len(group.domains), group.trust, len(group.value)),
            reverse=True,
        )
        best = ranked[0]
        support = len(best.domains)
        total_domains = len(distinct_domains(
            [source.domain for group in groups.values() for source in group.sources]))
        confidence = 0.32 + 0.14 * min(support, 4) + 0.22 * best.trust
        if support == 1:
            confidence -= 0.08
        if any(source.fetched for source in best.sources):
            confidence += 0.03
        confidence = max(0.05, min(0.95, confidence))
        cell = Cell(
            entity=entity,
            attribute=attribute,
            value=best.value,
            confidence=confidence,
            sources=[source.id for source in best.sources[:4]],
            domains=best.domains,
            contested=total_domains >= 2 and support < total_domains,
        )
        options = [
            {"value": group.value, "domains": group.domains}
            for group in ranked[1:4]
        ]
        return cell, options

    @staticmethod
    def _summary_value(text: str, entity: str) -> str:
        if not text:
            return ""
        entity_key = _key(entity)
        fallback = ""
        for raw in text.replace("\n", ". ").split(". "):
            sentence = " ".join(raw.split()).strip(" .")
            if len(sentence) < 40:
                continue
            lower = sentence.lower()
            if any(marker in lower for marker in
                   ("cookie", "subscribe", "sign in", "privacy policy",
                    "enable javascript", "all rights reserved")):
                continue
            if entity_key and entity_key in _key(sentence):
                return sentence[:280]
            if not fallback:
                fallback = sentence[:280]
        return fallback

    async def _refine_with_llm(self, report: Report, plan: Plan) -> bool:
        used = False
        for entity in plan.entities:
            entity_sources = [
                source for source in report.sources if source.entity == entity]
            if not entity_sources:
                continue
            values = await self._cells_with_llm(
                report.question, entity, plan.attributes, entity_sources)
            if not values:
                continue
            used = True
            for attribute, value, confidence, ids in values:
                cell = report.cell(entity, attribute)
                if cell is None:
                    continue
                cell.value = value
                cell.confidence = max(0.05, min(0.95, confidence))
                cell.sources = ids
                cell.domains = distinct_domains([
                    source.domain for source in entity_sources
                    if source.id in ids])
                cell.contested = False
        return used

    async def _cells_with_llm(
        self,
        question: str,
        entity: str,
        attributes: Sequence[str],
        sources: Sequence[Source],
    ) -> List[Tuple[str, str, float, List[int]]]:
        numbered = "\n".join(
            f"[{source.id}] {source.title} — {source.url}\n"
            f"{' '.join(source.excerpt.split())[:900]}"
            for source in sources[:6]
        )
        prompt = (
            f"Question: {question}\n\n"
            f"Entity: {entity}\n"
            f"Attributes: {', '.join(attributes)}\n\n"
            f"Sources:\n{numbered}\n\n"
            "For each attribute, quote the value stated by a source for this "
            "entity. Do not infer, do not use another company's numbers, and "
            "cite the source id. Reply as JSON only: "
            '{"cells": [{"attribute": "...", "value": "...", '
            '"confidence": 0.0, "sources": [1]}]}'
        )
        try:
            reply = await self.llm.complete(
                [{"role": "user", "content": prompt}],
                system="You extract comparison-table cells. JSON only.",
            )
        except Exception as exc:
            log.info("llm extraction failed", extra={"error": str(exc)[:200]})
            return []
        payload = parse_json(reply)
        if not isinstance(payload, dict):
            return []
        raw_cells = payload.get("cells")
        if not isinstance(raw_cells, list):
            return []
        valid_ids = {source.id for source in sources}
        allowed = {attribute.lower(): attribute for attribute in attributes}
        results: List[Tuple[str, str, float, List[int]]] = []
        for item in raw_cells:
            if not isinstance(item, dict):
                continue
            attribute = allowed.get(str(item.get("attribute") or "").lower())
            value = " ".join(str(item.get("value") or "").split())[:300]
            if attribute is None or not value:
                continue
            ids = []
            for raw in item.get("sources") or []:
                try:
                    source_id = int(raw)
                except (TypeError, ValueError):
                    continue
                if source_id in valid_ids and source_id not in ids:
                    ids.append(source_id)
            if not ids:
                continue
            try:
                confidence = float(item.get("confidence") or 0.6)
            except (TypeError, ValueError):
                confidence = 0.6
            results.append((attribute, value, confidence, ids[:4]))
        return results

    # ------------------------------------------------------------ synthesis
    async def _synthesise(self, report: Report) -> str:
        if self.llm is not None and getattr(self.llm, "available", False):
            try:
                answer = await self._answer_with_llm(report)
                if answer:
                    report.llm_used = True
                    return answer
            except Exception as exc:
                log.warning("llm synthesis failed; using extractive answer",
                            extra={"error": str(exc)[:200]})
        return self._fallback_answer(report)

    async def _answer_with_llm(self, report: Report) -> str:
        table = "\n".join(
            f"- {cell.entity} / {cell.attribute}: {cell.value} "
            f"{''.join(f'[{i}]' for i in cell.sources[:2])}"
            for cell in report.cells if cell.filled
        )
        sources = "\n".join(
            f"[{source.id}] {source.title} — {source.url}"
            for source in report.sources
        )
        prompt = (
            f"Question: {report.question}\n\n"
            f"Extracted table:\n{table}\n\n"
            f"Sources:\n{sources}\n\n"
            "Write a direct answer of at most 120 words using [n] citations. "
            "Only state facts present in the table or sources. Mention any "
            "cell the sources disagreed on."
        )
        answer = await self.llm.complete(
            [{"role": "user", "content": prompt}],
            system="You are Jiro, a precise research assistant. Cite sources.",
        )
        return " ".join(str(answer or "").split())

    @staticmethod
    def _fallback_answer(report: Report) -> str:
        filled = [cell for cell in report.cells if cell.filled]
        filled.sort(key=lambda cell: cell.confidence, reverse=True)
        if not filled:
            return ("No supported values were extracted. The sources are listed "
                    "below; try a narrower question or a model for extraction.")
        lines = [
            f"Across {len(report.cited_sources())} cited sources, "
            f"{len(report.entities)} entities were compared:"
        ]
        for cell in filled[:5]:
            citations = "".join(f"[{i}]" for i in cell.sources[:2])
            lines.append(
                f"{cell.entity} — {cell.attribute}: {cell.value} {citations}"
            )
        lines.append(
            "(Extractive answer generated without an LLM. Confidence reflects "
            "source agreement and trust, not a probability of truth.)"
        )
        return "\n".join(lines)

    # --------------------------------------------------------------- storage
    @staticmethod
    def _event_key(question: str) -> str:
        return f"jiro agent: {' '.join(str(question or '').split())[:480]}"

    async def _recall(self, question: str) -> Optional[Report]:
        if self.memory is None:
            return None
        try:
            from jiro.memory.types import MemoryType

            hits = await self.memory.retrieve(
                question,
                owner_key_id=self.owner_key_id,
                types=(MemoryType.EPISODIC,),
                limit=10,
            )
        except Exception as exc:
            log.info("memory recall failed", extra={"error": str(exc)[:200]})
            return None
        event = self._event_key(question)
        for hit in hits:
            content = getattr(hit.record, "content", {}) or {}
            if str(content.get("event") or "") != event:
                continue
            for ref in content.get("artifact_refs") or []:
                path = _path_from_ref(str(ref))
                if path is None or not path.exists():
                    continue
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                    report = Report.from_dict(payload)
                except Exception:
                    continue
                if not report.answer:
                    continue
                report.cached = True
                report.memory_id = hit.record.id
                report.artifacts["json"] = str(path)
                markdown = path.with_suffix(".md")
                report.artifacts["markdown"] = (
                    str(markdown) if markdown.exists() else "")
                return report
        return None

    async def _remember(self, report: Report) -> None:
        try:
            from jiro.memory.types import (
                MemoryScope,
                Provenance,
                Verification,
            )
        except Exception:  # pragma: no cover - memory is a core package
            return
        scope = MemoryScope(owner_key_id=self.owner_key_id)
        now = self.clock()
        provenance = tuple(
            Provenance(
                source_kind="url",
                source_id=source.url,
                source_url=source.url,
                method="extracted",
                observed_at=now,
            )
            for source in report.cited_sources()[:5]
        )
        try:
            record, _ = await self.memory.record_episode(
                {
                    "event": self._event_key(report.question),
                    "outcome": "completed",
                    "summary": report.answer[:1200],
                    "artifact_refs": [
                        report.artifacts[key]
                        for key in ("json", "markdown")
                        if report.artifacts.get(key)
                    ],
                    "task_type": "jiro.agent",
                    "task_state": "completed",
                },
                scope=scope,
                title=report.question[:200],
                tags=("agent", "research"),
                provenance=provenance,
            )
            report.memory_id = record.id
        except Exception as exc:
            log.warning("episode was not stored", extra={
                "error": str(exc)[:300]})

        for cell in report.cells:
            if not cell.filled or cell.confidence < 0.35:
                continue
            refs = tuple(
                Provenance(
                    source_kind="url",
                    source_id=source.url,
                    source_url=source.url,
                    method="extracted",
                    observed_at=now,
                )
                for source in (report.source(i) for i in cell.sources)
                if source is not None
            )
            if not refs:
                continue
            try:
                await self.memory.record_fact(
                    cell.entity,
                    cell.attribute,
                    cell.value,
                    scope=scope,
                    confidence=cell.confidence,
                    verification=Verification.EXTRACTED,
                    verification_method=(
                        "cross-source" if len(cell.domains) >= 2
                        else "single-source"),
                    provenance=refs,
                    tags=("jiro-agent",),
                )
            except Exception as exc:
                log.info("fact was not stored", extra={
                    "entity": cell.entity, "attribute": cell.attribute,
                    "error": str(exc)[:200]})

    async def _update_trust(self, report: Report) -> List[str]:
        if self.trust is None:
            return []
        try:
            from jiro.trust.signal import SourceClaim
        except Exception:  # pragma: no cover
            return []

        groups: Dict[Tuple[str, str], List[Any]] = {}
        for cell in report.cells:
            if not cell.filled or not cell.sources:
                continue
            claims = groups.setdefault((cell.entity, cell.attribute), [])
            for source_id in cell.sources:
                source = report.source(source_id)
                if source is None or not source.domain:
                    continue
                claims.append(SourceClaim(
                    domain=source.domain,
                    text=cell.value,
                    url=source.url,
                    topic=f"{cell.entity} {cell.attribute}",
                ))
        moved: List[str] = []
        for (entity, attribute), claims in groups.items():
            if len(distinct_domains([claim.domain for claim in claims])) < 2:
                continue
            try:
                result = await self.trust.observe(
                    claims,
                    owner_key_id=self.owner_key_id,
                    topic=f"{entity} {attribute}",
                )
            except Exception as exc:
                log.info("trust update failed", extra={
                    "topic": f"{entity} {attribute}",
                    "error": str(exc)[:200]})
                continue
            for domain, signal in getattr(result, "signals", {}).items():
                if getattr(signal, "recordable", False) and domain not in moved:
                    moved.append(domain)
        report.trust_updated = sorted(moved)
        return report.trust_updated


def _path_from_ref(ref: str) -> Optional[Path]:
    if not ref:
        return None
    try:
        from urllib.parse import urlparse
        from urllib.request import url2pathname

        parsed = urlparse(ref)
        if parsed.scheme == "file":
            return Path(url2pathname(parsed.path))
        return Path(ref)
    except Exception:
        return None


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def _matching_group(groups: Dict[str, _Group], value: str) -> "_Group | None":
    group = groups.get(value_key(value))
    if group is not None:
        return group
    for existing in groups.values():
        if _values_agree(existing.value, value):
            return existing
    return None


def _clause(text: str) -> str:
    """The core claim, without a trailing aside.

    "Acme has 1,200 stars and ships weekly" and "Acme has 1,200 stars" state
    the same fact; the extra clause is not a contradiction.
    """
    normalised = " ".join(str(text or "").split()).lower()
    parts = re.split(r"\b(?:and|but|while|although|whereas)\b", normalised,
                     maxsplit=1)
    if len(parts) == 2 and len(parts[0].split()) >= 4:
        return parts[0]
    return normalised


def _values_agree(left: str, right: str) -> bool:
    """Near-duplicate sentences are corroboration, not contradiction.

    The numbers have to match exactly: "$20 per month" and "$40 per month" are
    a disagreement even though the sentences are otherwise identical.
    """
    left_key = value_key(_clause(left))
    right_key = value_key(_clause(right))
    if not left_key or not right_key:
        return False
    if _numbers(left) != _numbers(right):
        return False
    if left_key.startswith(right_key) or right_key.startswith(left_key):
        return True
    return SequenceMatcher(None, left_key, right_key).ratio() >= 0.85


def _numbers(text: str) -> Tuple[str, ...]:
    return tuple(re.findall(r"\d[\d,.]*", str(text or "")))


__all__ = ["AgentError", "ResearchAgent"]
