"""Procedural evidence: which engine actually worked, for which query shape.

The stored procedure table answers "how should this be done". This module
answers the narrower, empirical question the planner needs: *for this pattern,
which engine has been best?* It records outcomes, not preferences, and a
recommendation is only confident once there is enough evidence.

The pattern is deterministic: the first few content tokens of the query. That
keeps cardinality bounded (a query string is user text) and makes the same
question land in the same bucket across processes.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from jiro.memory.validation import tokenise

MAX_PATTERN_TOKENS = 4


def query_pattern(query: str) -> str:
    """Stable bucket for a query. Empty queries share the ``*`` bucket."""
    tokens = tokenise(query or "")
    if not tokens:
        return "*"
    return " ".join(tokens[:MAX_PATTERN_TOKENS])


@dataclass(frozen=True)
class EngineStat:
    pattern: str
    engine: str
    attempts: int
    successes: int
    best_count: int
    total_latency_ms: float
    last_used: Optional[float] = None

    @property
    def success_rate(self) -> float:
        return self.successes / self.attempts if self.attempts else 0.0

    @property
    def best_rate(self) -> float:
        return self.best_count / self.attempts if self.attempts else 0.0

    @property
    def average_latency_ms(self) -> float:
        return self.total_latency_ms / self.attempts if self.attempts else 0.0

    @property
    def score(self) -> float:
        """Laplace-smoothed success rate.

        The smoothing is what stops "1 attempt, 1 success" from outranking
        "14 successes out of 15" — the exact failure mode a raw ratio has.
        """
        return (self.successes + 1.0) / (self.attempts + 2.0)

    def to_dict(self) -> Dict[str, Any]:
        from jiro.memory.types import to_iso

        return {
            "pattern": self.pattern,
            "engine": self.engine,
            "attempts": self.attempts,
            "successes": self.successes,
            "best_count": self.best_count,
            "success_rate": round(self.success_rate, 4),
            "best_rate": round(self.best_rate, 4),
            "average_latency_ms": round(self.average_latency_ms, 2),
            "score": round(self.score, 4),
            "last_used": to_iso(self.last_used),
        }


@dataclass(frozen=True)
class EngineRecommendation:
    pattern: str
    engine: str
    score: float
    attempts: int
    success_rate: float
    confidence: str
    alternatives: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pattern": self.pattern,
            "engine": self.engine,
            "score": round(self.score, 4),
            "attempts": self.attempts,
            "success_rate": round(self.success_rate, 4),
            "confidence": self.confidence,
            "alternatives": self.alternatives,
            "basis": "observed outcomes, not a hard-coded preference",
        }


class EngineTracker:
    """Durable engine outcome statistics."""

    def __init__(
        self, db: Any, *, min_attempts: int = 3, clock=time.time,
    ) -> None:
        self._db = db
        self._min_attempts = max(1, int(min_attempts))
        self._clock = clock

    async def record(
        self, *, pattern: str, engine: str, success: bool, best: bool = False,
        latency_ms: float = 0.0, owner_key_id: Optional[str] = None,
        now: Optional[float] = None,
    ) -> None:
        bucket = (pattern or "*").strip()[:200] or "*"
        name = (engine or "unknown").strip()[:64] or "unknown"
        observed = self._clock() if now is None else float(now)
        await self._db.execute(
            "INSERT INTO memory_engine_stats("
            " owner_key_id, pattern, engine, attempts, successes, best_count,"
            " total_latency_ms, last_used)"
            " VALUES (?, ?, ?, 1, ?, ?, ?, ?)"
            " ON CONFLICT(owner_key_id, pattern, engine) DO UPDATE SET"
            "  attempts = memory_engine_stats.attempts + 1,"
            "  successes = memory_engine_stats.successes + excluded.successes,"
            "  best_count = memory_engine_stats.best_count + excluded.best_count,"
            "  total_latency_ms = memory_engine_stats.total_latency_ms"
            "                     + excluded.total_latency_ms,"
            "  last_used = excluded.last_used",
            (
                owner_key_id or "", bucket, name, 1 if success else 0,
                1 if best else 0, max(0.0, float(latency_ms)), observed,
            ),
        )

    async def stats(
        self, pattern: Optional[str] = None, *,
        owner_key_id: Optional[str] = None, limit: int = 20,
    ) -> List[EngineStat]:
        sql = (
            "SELECT * FROM memory_engine_stats WHERE owner_key_id = ?"
        )
        params: List[Any] = [owner_key_id or ""]
        if pattern is not None:
            sql += " AND pattern = ?"
            params.append(pattern)
        sql += " ORDER BY (successes + 1.0) / (attempts + 2.0) DESC, attempts DESC"
        sql += " LIMIT ?"
        params.append(max(1, min(int(limit), 200)))
        rows = await self._db.fetchall(sql, tuple(params))
        return [self._row_to_stat(row) for row in rows]

    async def recommend(
        self, pattern: str, *, owner_key_id: Optional[str] = None,
        min_attempts: Optional[int] = None,
    ) -> Optional[EngineRecommendation]:
        """Best engine for a pattern, with an explicit confidence label."""
        rows = await self.stats(pattern, owner_key_id=owner_key_id, limit=50)
        threshold = (self._min_attempts if min_attempts is None
                     else max(1, int(min_attempts)))
        eligible = [row for row in rows if row.attempts >= threshold]
        if not eligible:
            return None
        eligible.sort(key=lambda row: (
            -row.score, -row.best_rate, row.average_latency_ms, row.engine))
        best = eligible[0]
        confidence = "high" if best.attempts >= threshold * 3 else "medium"
        return EngineRecommendation(
            pattern=pattern,
            engine=best.engine,
            score=best.score,
            attempts=best.attempts,
            success_rate=best.success_rate,
            confidence=confidence,
            alternatives=[row.to_dict() for row in eligible[1:4]],
        )

    async def forget(self, *, owner_key_id: Optional[str] = None) -> int:
        row = await self._db.fetchone(
            "SELECT COUNT(*) AS n FROM memory_engine_stats WHERE owner_key_id = ?",
            (owner_key_id or "",),
        )
        removed = int(row["n"]) if row else 0
        await self._db.execute(
            "DELETE FROM memory_engine_stats WHERE owner_key_id = ?",
            (owner_key_id or "",),
        )
        return removed

    def _row_to_stat(self, row: Any) -> EngineStat:
        return EngineStat(
            pattern=str(row["pattern"]),
            engine=str(row["engine"]),
            attempts=int(row["attempts"]),
            successes=int(row["successes"]),
            best_count=int(row["best_count"]),
            total_latency_ms=float(row["total_latency_ms"]),
            last_used=float(row["last_used"]),
        )


__all__ = [
    "EngineRecommendation",
    "EngineStat",
    "EngineTracker",
    "MAX_PATTERN_TOKENS",
    "query_pattern",
]
