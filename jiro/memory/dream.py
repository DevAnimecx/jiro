"""The dreaming pass: offline curation, deduplication and consolidation.

A memory store that only grows becomes a log, not a memory. This pass runs on a
schedule (or on demand) and does four bounded things:

1. **Expire** working memory whose TTL has passed.
2. **Apply retention** to types with a configured window.
3. **Consolidate** near-identical episodes: one canonical record survives, the
   duplicates are marked superseded with a link to it. Nothing is erased, so the
   history remains auditable.
4. **Report** exactly what changed, including the before/after count and the
   percentage reduction.

Consolidation never merges across owners or scopes, never merges different event
types, and never merges a semantic fact into another claim. Those are the
mistakes that turn "dedupe" into data loss.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from jiro.log import get_logger
from jiro.memory.repository import RetrievalQuery
from jiro.memory.types import (
    MemoryRecord,
    MemoryStatus,
    MemoryType,
    to_iso,
)
from jiro.memory.validation import near_duplicate, normalise_text

log = get_logger("jiro.memory.dream")


@dataclass(frozen=True)
class DreamReport:
    started_at: float
    duration_ms: float
    scanned: int
    merged: int
    expired: int
    purged: int
    before: int
    after: int
    reduction_pct: float
    groups: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "started_at": to_iso(self.started_at),
            "duration_ms": round(self.duration_ms, 2),
            "scanned": self.scanned,
            "merged": self.merged,
            "expired": self.expired,
            "purged": self.purged,
            "before": self.before,
            "after": self.after,
            "reduction_pct": round(self.reduction_pct, 2),
            "groups": self.groups[:50],
            "guarantee": (
                "merged records are superseded, not erased; every merge keeps "
                "a superseded_by link to the canonical record"
            ),
        }


class Dreamer:
    """Bounded, owner-scoped consolidation."""

    def __init__(
        self, service: Any, *, near_duplicate_threshold: float = 0.85,
        clock=time.time,
    ) -> None:
        self._service = service
        self._threshold = max(0.5, min(float(near_duplicate_threshold), 1.0))
        self._clock = clock

    async def run(
        self, *, owner_key_id: Optional[str] = None, max_scan: int = 2000,
    ) -> DreamReport:
        started = self._clock()
        before = await self._count(owner_key_id)
        expired = await self._service.sweep_expired()
        purged = await self._service.apply_retention()

        records = await self._load(owner_key_id, max_scan=max_scan)
        scanned = len(records)
        merged, groups = await self._consolidate(records, owner_key_id)
        after = await self._count(owner_key_id)
        reduction = ((before - after) / before * 100.0) if before else 0.0
        report = DreamReport(
            started_at=started,
            duration_ms=max(0.0, (self._clock() - started) * 1000.0),
            scanned=scanned,
            merged=merged,
            expired=expired,
            purged=purged,
            before=before,
            after=after,
            reduction_pct=max(0.0, reduction),
            groups=groups,
        )
        log.info("memory dream complete", extra={
            "owner": owner_key_id or "",
            "before": before, "after": after, "merged": merged,
            "reduction_pct": round(reduction, 2),
        })
        return report

    async def _consolidate(
        self, records: List[MemoryRecord], owner_key_id: Optional[str]
    ) -> Tuple[int, List[Dict[str, Any]]]:
        """Group comparable records and supersede the duplicates."""
        canonicals: List[MemoryRecord] = []
        merged = 0
        groups: List[Dict[str, Any]] = []
        for record in records:
            if record.memory_type is not MemoryType.EPISODIC:
                continue
            canonical = self._match(record, canonicals)
            if canonical is None:
                canonicals.append(record)
                continue
            now = self._clock()
            try:
                await self._service.repo.link_supersede(
                    new_id=canonical.id, old_id=record.id, now=now)
                await self._service.repo.set_status(
                    record.id,
                    owner_key_id=record.scope.owner_key_id,
                    status=MemoryStatus.SUPERSEDED,
                    now=now,
                    extra={
                        "superseded_by_id": canonical.id,
                        "dream_merged_into": canonical.id,
                    },
                )
            except Exception as exc:  # pragma: no cover - defensive
                log.warning("dream merge failed", extra={
                    "memory_id": record.id, "error": str(exc)[:200]})
                continue
            merged += 1
            for group in groups:
                if group["canonical_id"] == canonical.id:
                    group["merged_ids"].append(record.id)
                    break
            else:
                groups.append({
                    "canonical_id": canonical.id,
                    "merged_ids": [record.id],
                    "reason": "near-duplicate episodic content",
                })
        return merged, groups

    def _match(
        self, record: MemoryRecord, canonicals: List[MemoryRecord]
    ) -> Optional[MemoryRecord]:
        event = str(record.content.get("event", ""))
        text = record.content_text or record.title
        for candidate in reversed(canonicals):
            if candidate.scope.key != record.scope.key:
                continue
            if str(candidate.content.get("event", "")) != event:
                continue
            candidate_text = candidate.content_text or candidate.title
            if normalise_text(candidate_text) == normalise_text(text):
                return candidate
            if near_duplicate(candidate_text, text, threshold=self._threshold):
                return candidate
        return None

    async def _load(
        self, owner_key_id: Optional[str], *, max_scan: int
    ) -> List[MemoryRecord]:
        list_owner = getattr(self._service.repo, "list_owner", None)
        if list_owner is not None:
            return await list_owner(
                owner_key_id=owner_key_id,
                limit=max(1, min(int(max_scan), 10_000)),
                types=(MemoryType.EPISODIC,),
            )
        page = await self._service.repo.search(RetrievalQuery(
            owner_key_id=owner_key_id,
            types=(MemoryType.EPISODIC,),
            limit=max(1, min(int(max_scan), 2000)),
        ))
        return [row for row in page.hits if isinstance(row, MemoryRecord)]

    async def _count(self, owner_key_id: Optional[str]) -> int:
        store_stats = getattr(self._service.repo, "store_stats", None)
        if store_stats is not None:
            stats = await store_stats(owner_key_id=owner_key_id)
            # The consolidation metric is *active* records. Superseded records
            # are retained for audit and must not make a merge look like a
            # no-op in the reduction percentage.
            by_status = stats.get("by_status") or {}
            if "active" in by_status:
                return int(by_status["active"])
            return int(stats.get("total", 0))
        total = 0
        for memory_type in MemoryType:
            total += await self._service.repo.scope_count(
                owner_key_id=owner_key_id, memory_type=memory_type)
        return total


__all__ = ["DreamReport", "Dreamer"]
