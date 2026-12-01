"""Episodic capture for searches, scrapes and agent runs.

Every interaction becomes an episode: what happened, how long it took, which
sources came back, and whether it worked. Episodes are evidence, not a cache —
they are written with ``idempotent=False`` because two identical queries at
different times are two different events.

Writes are best-effort by contract. The caller (an HTTP hook) must never let a
memory failure change the response to a search or scrape; :mod:`jiro.memory.hooks`
enforces that.
"""

from __future__ import annotations

import time
from typing import Any, List, Optional, Sequence
from urllib.parse import urlsplit

from jiro.log import get_logger
from jiro.memory.procedural import EngineTracker, query_pattern
from jiro.memory.temporal import TemporalIndex, normalise_url
from jiro.memory.types import (
    MemoryRecord,
    MemoryScope,
    MemoryType,
    Provenance,
    ScopeKind,
    dedup_digest,
)

log = get_logger("jiro.memory.episodic")

MAX_LINKS = 20
MAX_TITLES = 5


def _global_scope(owner_key_id: Optional[str]) -> MemoryScope:
    return MemoryScope(kind=ScopeKind.GLOBAL, owner_key_id=owner_key_id)


def _result_link(item: Any) -> str:
    if isinstance(item, dict):
        return str(item.get("link") or item.get("url") or "")
    return str(getattr(item, "link", "") or getattr(item, "url", "") or "")


def _result_title(item: Any) -> str:
    if isinstance(item, dict):
        return str(item.get("title") or "")
    return str(getattr(item, "title", "") or "")


def _domain(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


class InteractionRecorder:
    """Turn runtime interactions into episodic memories and side evidence."""

    def __init__(
        self,
        service: Any,
        *,
        temporal: Optional[TemporalIndex] = None,
        engines: Optional[EngineTracker] = None,
        clock=time.time,
    ) -> None:
        self._service = service
        self._temporal = temporal
        self._engines = engines
        self._clock = clock

    async def record_search(
        self, *, query: str, engine: str, results: Sequence[Any] = (),
        duration_ms: float = 0.0, status: str = "ok",
        cached: bool = False, owner_key_id: Optional[str] = None,
        error_code: Optional[str] = None,
    ) -> Optional[MemoryRecord]:
        links = [link for link in (_result_link(item) for item in results)
                 if link][:MAX_LINKS]
        titles = [title for title in (_result_title(item) for item in results)
                  if title][:MAX_TITLES]
        summary_parts = [
            f'query="{query[:300]}"',
            f"engine={engine or 'unknown'}",
            f"results={len(results)}",
            f"cached={bool(cached)}",
        ]
        if titles:
            summary_parts.append("top=" + " | ".join(titles))
        content = {
            "event": "search.completed" if status == "ok" else "search.failed",
            "outcome": status,
            "outcome_kind": "success" if status == "ok" else "failure",
            "duration_ms": round(max(0.0, float(duration_ms)), 3),
            "summary": " ".join(summary_parts)[:4000],
            "links": links,
        }
        if error_code:
            content["error_code"] = str(error_code)[:64]
        now = self._clock()
        record, _ = await self._service.record_episode(
            content,
            scope=_global_scope(owner_key_id),
            title=f"search: {query[:120]}",
            tags=("search", engine or "unknown"),
            importance=min(0.9, 0.4 + len(results) / 50.0),
            provenance=(Provenance(
                source_kind="search",
                source_id="search:" + dedup_digest(query, engine, int(now)),
                method="observed",
                observed_at=now,
            ),),
            idempotent=False,
        )
        if self._engines is not None:
            try:
                await self._engines.record(
                    pattern=query_pattern(query),
                    engine=engine or "unknown",
                    success=status == "ok" and len(results) > 0,
                    best=status == "ok" and len(results) > 0,
                    latency_ms=duration_ms,
                    owner_key_id=owner_key_id,
                    now=now,
                )
            except Exception:  # pragma: no cover - evidence is best effort
                log.warning("engine outcome not recorded",
                            extra={"engine": engine})
        return record

    async def record_scrape(
        self, *, url: str, title: str = "", content: str = "",
        status_code: int = 200, duration_ms: float = 0.0,
        owner_key_id: Optional[str] = None, cached: bool = False,
        content_type: str = "text",
    ) -> Optional[MemoryRecord]:
        try:
            canonical = normalise_url(url)
        except Exception:
            canonical = url
        domain = _domain(canonical)
        summary = (
            f'url="{canonical[:500]}" title="{title[:200]}" '
            f"chars={len(content)} status={status_code} cached={bool(cached)}"
        )
        now = self._clock()
        record, _ = await self._service.record_episode(
            {
                "event": "scrape.completed" if status_code < 400 else "scrape.failed",
                "outcome": "ok" if status_code < 400 else "error",
                "outcome_kind": "success" if status_code < 400 else "failure",
                "duration_ms": round(max(0.0, float(duration_ms)), 3),
                "summary": summary[:4000],
                "links": [canonical],
            },
            scope=_global_scope(owner_key_id),
            title=f"scrape: {title or canonical}"[:200],
            tags=("scrape", domain or "unknown", content_type),
            importance=0.55,
            provenance=(Provenance(
                source_kind="url",
                source_id=canonical,
                source_url=canonical,
                method="observed",
                observed_at=now,
            ),),
            idempotent=False,
        )
        if self._temporal is not None and content:
            try:
                await self._temporal.record(
                    canonical, content,
                    owner_key_id=owner_key_id,
                    title=title,
                    status_code=status_code,
                    metadata={"content_type": content_type,
                              "cached": bool(cached)},
                    fetched_at=now,
                )
            except Exception:  # pragma: no cover - snapshot is best effort
                log.warning("url snapshot not recorded",
                            extra={"url": canonical[:200]})
        return record

    async def record_agent(
        self, *, question: str, sources: Sequence[str] = (),
        duration_ms: float = 0.0, status: str = "ok",
        owner_key_id: Optional[str] = None, steps: int = 0,
    ) -> Optional[MemoryRecord]:
        now = self._clock()
        links = [str(source)[:500] for source in sources if source][:MAX_LINKS]
        record, _ = await self._service.record_episode(
            {
                "event": "agent.completed" if status == "ok" else "agent.failed",
                "outcome": status,
                "outcome_kind": "success" if status == "ok" else "failure",
                "duration_ms": round(max(0.0, float(duration_ms)), 3),
                "summary": (
                    f'question="{question[:400]}" sources={len(links)} '
                    f"steps={int(steps)}"
                )[:4000],
                "links": links,
            },
            scope=_global_scope(owner_key_id),
            title=f"agent: {question[:120]}",
            tags=("agent",),
            importance=0.7,
            provenance=(Provenance(
                source_kind="agent",
                source_id="agent:" + dedup_digest(question, int(now)),
                method="observed",
                observed_at=now,
            ),),
            idempotent=False,
        )
        return record

    async def recent(
        self, *, owner_key_id: Optional[str] = None, limit: int = 10
    ) -> List[MemoryRecord]:
        hits = await self._service.retrieve(
            "", scope=_global_scope(owner_key_id),
            types=(MemoryType.EPISODIC,), limit=limit)
        return [hit.record for hit in hits]


__all__ = ["InteractionRecorder", "MAX_LINKS", "MAX_TITLES"]
