"""The source trust graph: domains are nodes, corroboration is the edge.

The posterior in :mod:`jiro.memory.trust` answers "how has this domain behaved
for me?". The graph answers the follow-up question: "who agrees with it?".
Edges are undirected in meaning and stored in a canonical (sorted) order so two
callers cannot create mirror copies. Every edge is scoped to the owner key, like
the rest of the memory layer.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional

from jiro.log import get_logger
from jiro.memory.errors import MemoryValidationError
from jiro.memory.trust import TrustScore, TrustStore, normalise_domain
from jiro.trust.signal import SignalReport, SourceClaim, derive_signals

log = get_logger("jiro.trust.graph")

EDGE_KINDS = ("corroborates", "contradicts")


@dataclass(frozen=True)
class TrustEdge:
    source: str
    target: str
    kind: str = "corroborates"
    topic: str = ""
    weight: float = 1.0
    observations: int = 1
    first_seen: Optional[float] = None
    last_seen: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        from jiro.memory.types import to_iso

        return {
            "source": self.source,
            "target": self.target,
            "kind": self.kind,
            "topic": self.topic,
            "weight": round(self.weight, 4),
            "observations": self.observations,
            "first_seen": to_iso(self.first_seen),
            "last_seen": to_iso(self.last_seen),
        }


class TrustGraph:
    """Durable corroboration edges over the memory database."""

    def __init__(self, db: Any, *, clock=time.time) -> None:
        self._db = db
        self._clock = clock

    async def link(
        self,
        source: str,
        target: str,
        *,
        kind: str = "corroborates",
        topic: str = "",
        weight: float = 1.0,
        owner_key_id: Optional[str] = None,
        now: Optional[float] = None,
    ) -> TrustEdge:
        if kind not in EDGE_KINDS:
            raise MemoryValidationError(
                f"edge kind must be one of {EDGE_KINDS}",
                details={"received": kind},
            )
        left = normalise_domain(source)
        right = normalise_domain(target)
        if left == right:
            raise MemoryValidationError(
                "an edge needs two independent domains",
                details={"domain": left},
            )
        first, second = sorted((left, right))
        value = max(0.1, min(float(weight), 5.0))
        observed = self._clock() if now is None else float(now)
        owner = owner_key_id or ""
        await self._db.execute(
            "INSERT INTO trust_edges("
            " owner_key_id, source, target, kind, topic, weight, observations,"
            " first_seen, last_seen)"
            " VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)"
            " ON CONFLICT(owner_key_id, source, target, kind, topic)"
            " DO UPDATE SET"
            "  weight = MIN(5.0, trust_edges.weight + excluded.weight),"
            "  observations = trust_edges.observations + 1,"
            "  last_seen = excluded.last_seen",
            (owner, first, second, kind, str(topic or "")[:300], value,
             observed, observed),
        )
        row = await self._db.fetchone(
            "SELECT * FROM trust_edges WHERE owner_key_id = ? AND source = ?"
            " AND target = ? AND kind = ? AND topic = ?",
            (owner, first, second, kind, str(topic or "")[:300]),
        )
        return self._row_to_edge(row) if row else TrustEdge(
            source=first, target=second, kind=kind, topic=str(topic or ""),
            weight=value, observations=1, first_seen=observed,
            last_seen=observed,
        )

    async def edges_for(
        self,
        domain: str,
        *,
        owner_key_id: Optional[str] = None,
        kind: Optional[str] = None,
        limit: int = 50,
    ) -> List[TrustEdge]:
        host = normalise_domain(domain)
        params: List[Any] = [owner_key_id or "", host, host]
        clause = ""
        if kind is not None:
            if kind not in EDGE_KINDS:
                raise MemoryValidationError(
                    f"edge kind must be one of {EDGE_KINDS}",
                    details={"received": kind},
                )
            clause = " AND kind = ?"
            params.append(kind)
        params.append(max(1, min(int(limit), 200)))
        rows = await self._db.fetchall(
            "SELECT * FROM trust_edges WHERE owner_key_id = ?"
            " AND (source = ? OR target = ?)" + clause +
            " ORDER BY last_seen DESC, weight DESC LIMIT ?",
            tuple(params),
        )
        return [self._row_to_edge(row) for row in rows]

    async def neighbours(
        self,
        domain: str,
        *,
        owner_key_id: Optional[str] = None,
        kind: Optional[str] = None,
        limit: int = 50,
    ) -> List[str]:
        host = normalise_domain(domain)
        found: List[str] = []
        for edge in await self.edges_for(
            host, owner_key_id=owner_key_id, kind=kind, limit=limit
        ):
            other = edge.target if edge.source == host else edge.source
            if other != host and other not in found:
                found.append(other)
        return found

    async def node(
        self,
        domain: str,
        *,
        owner_key_id: Optional[str] = None,
        store: Optional[TrustStore] = None,
        limit: int = 50,
    ) -> Dict[str, Any]:
        host = normalise_domain(domain)
        edges = await self.edges_for(
            host, owner_key_id=owner_key_id, limit=limit)
        payload: Dict[str, Any] = {
            "domain": host,
            "edges": [edge.to_dict() for edge in edges],
            "corroborators": [
                edge.target if edge.source == host else edge.source
                for edge in edges if edge.kind == "corroborates"
            ],
            "contradictors": [
                edge.target if edge.source == host else edge.source
                for edge in edges if edge.kind == "contradicts"
            ],
        }
        if store is not None:
            payload["trust"] = (
                await store.get(host, owner_key_id=owner_key_id)).to_dict()
        return payload

    async def stats(self, *, owner_key_id: Optional[str] = None) -> Dict[str, int]:
        owner = owner_key_id or ""
        rows = await self._db.fetchall(
            "SELECT kind, COUNT(*) AS n FROM trust_edges"
            " WHERE owner_key_id = ? GROUP BY kind",
            (owner,),
        )
        counts = {str(row["kind"]): int(row["n"]) for row in rows}
        nodes = await self._db.fetchall(
            "SELECT source AS domain FROM trust_edges WHERE owner_key_id = ?"
            " UNION SELECT target AS domain FROM trust_edges"
            " WHERE owner_key_id = ?",
            (owner, owner),
        )
        return {
            "domains": len(nodes),
            "edges": sum(counts.values()),
            "corroborations": counts.get("corroborates", 0),
            "contradictions": counts.get("contradicts", 0),
        }

    async def forget(self, *, owner_key_id: Optional[str] = None) -> int:
        owner = owner_key_id or ""
        row = await self._db.fetchone(
            "SELECT COUNT(*) AS n FROM trust_edges WHERE owner_key_id = ?",
            (owner,),
        )
        count = int(row["n"]) if row else 0
        await self._db.execute(
            "DELETE FROM trust_edges WHERE owner_key_id = ?", (owner,))
        return count

    def _row_to_edge(self, row: Any) -> TrustEdge:
        return TrustEdge(
            source=str(row["source"]),
            target=str(row["target"]),
            kind=str(row["kind"]),
            topic=str(row["topic"] or ""),
            weight=float(row["weight"]),
            observations=int(row["observations"]),
            first_seen=float(row["first_seen"]),
            last_seen=float(row["last_seen"]),
        )


class TrustEngine:
    """The store and the graph behind one API, so callers need only this."""

    def __init__(
        self,
        db: Any,
        *,
        store: Optional[TrustStore] = None,
        graph: Optional[TrustGraph] = None,
        clock=time.time,
    ) -> None:
        self.db = db
        self._clock = clock
        self.store = store or TrustStore(db, clock=clock)
        self.graph = graph or TrustGraph(db, clock=clock)

    @property
    def trust(self) -> TrustStore:
        """Compatibility alias for callers that expect a ``TrustStore``."""
        return self.store

    async def get(
        self, domain: str, *, owner_key_id: Optional[str] = None
    ) -> TrustScore:
        return await self.store.get(domain, owner_key_id=owner_key_id)

    async def top(self, **kwargs: Any) -> List[TrustScore]:
        return await self.store.top(**kwargs)

    async def distribution(self, **kwargs: Any) -> Dict[str, int]:
        return await self.store.distribution(**kwargs)

    async def overrides(self, **kwargs: Any) -> List[Any]:
        return await self.store.overrides(**kwargs)

    async def override(
        self, domain: str, score: float, *, reason: str = "",
        owner_key_id: Optional[str] = None, now: Optional[float] = None,
    ) -> TrustScore:
        return await self.store.set_override(
            domain, score, reason=reason, owner_key_id=owner_key_id, now=now)

    async def clear_override(
        self, domain: str, *, owner_key_id: Optional[str] = None
    ) -> bool:
        return await self.store.clear_override(
            domain, owner_key_id=owner_key_id)

    async def observe(
        self,
        claims: Iterable[SourceClaim],
        *,
        owner_key_id: Optional[str] = None,
        topic: str = "",
        now: Optional[float] = None,
    ) -> SignalReport:
        """Derive signals, write graph edges, then move the posteriors."""
        observed = self._clock() if now is None else float(now)
        report = derive_signals(claims, now=observed, topic=topic)
        for relation in report.relations:
            try:
                await self.graph.link(
                    relation.source,
                    relation.target,
                    kind=relation.kind,
                    topic=relation.topic,
                    owner_key_id=owner_key_id,
                    now=observed,
                )
            except MemoryValidationError:
                # A malformed pair is a data problem, not a reason to lose the
                # rest of a query's evidence.
                log.warning("skipping invalid trust edge", extra={
                    "source": relation.source,
                    "target": relation.target,
                })
        for signal in report.signals.values():
            if not signal.recordable:
                # Accuracy is unobservable without a second independent source.
                # Appearing in a result set is not evidence of being right.
                continue
            outcome = signal.outcome()
            if outcome is None:
                continue
            await self.store.record(
                signal.domain,
                owner_key_id=owner_key_id,
                outcome=outcome,
                weight=signal.weight(),
                accuracy=signal.accuracy,
                freshness=signal.freshness,
                consistency=signal.consistency,
                corroboration=signal.corroboration,
                now=observed,
            )
        return report

    async def record_query(
        self,
        facts: Iterable[Any],
        topic: str,
        *,
        owner_key_id: Optional[str] = None,
        now: Optional[float] = None,
    ) -> SignalReport:
        """Record trust evidence from a completed web query's facts."""
        claims: List[SourceClaim] = []
        for fact in facts:
            text = str(getattr(fact, "text", "") or "").strip()
            if not text:
                continue
            claims.append(SourceClaim(
                domain=str(getattr(fact, "domain", "") or ""),
                text=text,
                url=str(getattr(fact, "url", "") or ""),
                age_days=getattr(fact, "freshness_days", None),
                topic=topic,
            ))
        if not claims:
            return SignalReport(signals={}, relations=[], unknown=[])
        return await self.observe(
            claims, owner_key_id=owner_key_id, topic=topic, now=now)

    async def report(self, **kwargs: Any) -> Any:
        from jiro.trust.report import build_report

        return await build_report(self.store, **kwargs)

    async def forget(self, *, owner_key_id: Optional[str] = None) -> int:
        removed = await self.store.forget(owner_key_id=owner_key_id)
        await self.graph.forget(owner_key_id=owner_key_id)
        return removed


__all__ = [
    "EDGE_KINDS",
    "TrustEdge",
    "TrustEngine",
    "TrustGraph",
]
