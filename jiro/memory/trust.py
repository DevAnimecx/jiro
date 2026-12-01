"""Rolling per-domain trust, updated with a Beta posterior.

A domain does not get a hand-set tier. It starts at the prior
``Beta(prior_alpha, prior_beta)`` (0.5 by default) and moves as interactions
are observed. Each interaction records *why* it moved through four components:

* **accuracy** — did the source say something that held up?
* **freshness** — how recent is the material?
* **consistency** — did repeated observations agree?
* **corroboration** — did an independent source confirm it?

The posterior is the score. The components are exposed so a caller can see the
evidence instead of trusting an opaque number. Nothing here is a probability
that a page is "true"; it is a calibrated record of past interactions.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from jiro.log import get_logger
from jiro.memory.errors import MemoryValidationError
from jiro.memory.types import to_iso

log = get_logger("jiro.memory.trust")

#: EWMA weight for a new component observation. Deliberately small: one good
#: scrape should not erase a long history of contradictions.
COMPONENT_ALPHA = 0.3

#: Closed set. A caller cannot invent an outcome that silently maps to "good".
OUTCOMES = ("good", "bad")


def normalise_domain(value: str) -> str:
    """Reduce a URL or hostname to a bare, lowercase registrable host.

    Keeps the public suffix and one label, so ``news.example.co.uk`` stays
    ``example.co.uk`` rather than collapsing to ``co.uk``. This is a
    best-effort normaliser, not a public-suffix list.
    """
    raw = (value or "").strip()
    if not raw:
        raise MemoryValidationError("domain must be a non-empty string")
    if "://" not in raw:
        raw = "https://" + raw
    host = (urlsplit(raw).hostname or "").strip().lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if not host or "." not in host and host != "localhost":
        raise MemoryValidationError(
            f"'{value}' is not a usable domain",
            details={"hint": "pass a hostname such as example.com"},
        )
    if len(host) > 253:
        raise MemoryValidationError("domain exceeds 253 characters")
    labels = host.split(".")
    if len(labels) >= 3 and labels[-2] in {
        "co", "com", "org", "net", "gov", "ac", "edu",
    } and len(labels[-1]) == 2:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


@dataclass(frozen=True)
class TrustScore:
    """A domain's posterior plus the evidence behind it."""

    domain: str
    score: float
    alpha: float
    beta: float
    interactions: int = 0
    verified: int = 0
    components: Dict[str, float] = field(default_factory=dict)
    last_updated: Optional[float] = None
    known: bool = True
    overridden: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "domain": self.domain,
            "score": round(self.score, 4),
            "known": self.known,
            "overridden": self.overridden,
            "posterior": {"alpha": round(self.alpha, 4),
                          "beta": round(self.beta, 4)},
            "interactions": self.interactions,
            "verified": self.verified,
            "components": {k: round(v, 4) for k, v in self.components.items()},
            "last_updated": to_iso(self.last_updated),
            "interpretation": (
                "score is the Beta posterior mean over observed interactions; "
                "it is not a truth probability"
            ),
        }


@dataclass(frozen=True)
class TrustOverride:
    """A manual score that wins over the posterior until it is cleared."""

    domain: str
    score: float
    reason: str = ""
    created_at: Optional[float] = None
    updated_at: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "domain": self.domain,
            "score": round(self.score, 4),
            "reason": self.reason,
            "created_at": to_iso(self.created_at),
            "updated_at": to_iso(self.updated_at),
        }


class TrustStore:
    """Durable trust scores, scoped by owner."""

    def __init__(
        self, db: Any, *, prior_alpha: float = 2.0, prior_beta: float = 2.0,
        clock=time.time,
    ) -> None:
        if prior_alpha <= 0 or prior_beta <= 0:
            raise MemoryValidationError("trust priors must be > 0")
        self._db = db
        self._prior_alpha = float(prior_alpha)
        self._prior_beta = float(prior_beta)
        self._clock = clock

    @property
    def prior(self) -> Dict[str, float]:
        return {"alpha": self._prior_alpha, "beta": self._prior_beta}

    async def record(
        self, domain: str, *, owner_key_id: Optional[str] = None,
        outcome: str = "good", verified: bool = False, weight: float = 1.0,
        accuracy: Optional[float] = None, freshness: Optional[float] = None,
        consistency: Optional[float] = None,
        corroboration: Optional[float] = None,
        now: Optional[float] = None,
    ) -> TrustScore:
        """Apply one interaction and return the updated posterior.

        ``weight`` scales the evidence, bounded to ``[0.1, 5]`` so a caller
        cannot move the posterior arbitrarily far with one call. Component
        values, when supplied, are clamped to ``[0, 1]``.
        """
        host = normalise_domain(domain)
        if outcome not in OUTCOMES:
            raise MemoryValidationError(
                f"outcome must be one of {OUTCOMES}",
                details={"received": outcome},
            )
        weight = max(0.1, min(float(weight), 5.0))
        observed = self._clock() if now is None else float(now)
        owner = owner_key_id or ""

        row = await self._db.fetchone(
            "SELECT * FROM memory_domain_trust"
            " WHERE owner_key_id = ? AND domain = ?",
            (owner, host),
        )
        alpha = float(row["alpha"]) if row else self._prior_alpha
        beta = float(row["beta"]) if row else self._prior_beta
        interactions = int(row["interactions"]) if row else 0
        verified_count = int(row["verified"]) if row else 0
        components = {
            "accuracy": float(row["accuracy"]) if row else 0.5,
            "freshness": float(row["freshness"]) if row else 0.5,
            "consistency": float(row["consistency"]) if row else 0.5,
            "corroboration": float(row["corroboration"]) if row else 0.5,
        }

        good = outcome == "good"
        if good:
            alpha += weight
        else:
            beta += weight
        if verified:
            verified_count += 1
            # Verification is stronger evidence than a bare observation.
            if good:
                alpha += weight * 0.5
            else:
                beta += weight * 0.5
        interactions += 1

        updates = {
            "accuracy": accuracy if accuracy is not None else (1.0 if good else 0.0),
            "freshness": freshness,
            "consistency": consistency,
            "corroboration": corroboration if corroboration is not None else (
                1.0 if verified else 0.5),
        }
        for name, value in updates.items():
            if value is None:
                continue
            value = max(0.0, min(float(value), 1.0))
            components[name] = (
                (1.0 - COMPONENT_ALPHA) * components[name]
                + COMPONENT_ALPHA * value
            )

        await self._db.execute(
            "INSERT INTO memory_domain_trust("
            " owner_key_id, domain, alpha, beta, interactions, verified,"
            " accuracy, freshness, consistency, corroboration, last_updated)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(owner_key_id, domain) DO UPDATE SET"
            "  alpha = excluded.alpha, beta = excluded.beta,"
            "  interactions = excluded.interactions,"
            "  verified = excluded.verified,"
            "  accuracy = excluded.accuracy, freshness = excluded.freshness,"
            "  consistency = excluded.consistency,"
            "  corroboration = excluded.corroboration,"
            "  last_updated = excluded.last_updated",
            (
                owner, host, alpha, beta, interactions, verified_count,
                components["accuracy"], components["freshness"],
                components["consistency"], components["corroboration"],
                observed,
            ),
        )
        return TrustScore(
            domain=host,
            score=alpha / (alpha + beta),
            alpha=alpha,
            beta=beta,
            interactions=interactions,
            verified=verified_count,
            components=components,
            last_updated=observed,
        )

    async def get(
        self, domain: str, *, owner_key_id: Optional[str] = None
    ) -> TrustScore:
        host = normalise_domain(domain)
        owner = owner_key_id or ""
        override = await self.get_override(host, owner_key_id=owner)
        row = await self._db.fetchone(
            "SELECT * FROM memory_domain_trust"
            " WHERE owner_key_id = ? AND domain = ?",
            (owner, host),
        )
        if row is None:
            base = TrustScore(
                domain=host,
                score=self._prior_alpha / (self._prior_alpha + self._prior_beta),
                alpha=self._prior_alpha,
                beta=self._prior_beta,
                components={
                    "accuracy": 0.5, "freshness": 0.5,
                    "consistency": 0.5, "corroboration": 0.5,
                },
                known=False,
            )
        else:
            base = self._row_to_score(row)
        if override is None:
            return base
        return replace(base, score=override.score, known=True, overridden=True)

    async def get_override(
        self, domain: str, *, owner_key_id: Optional[str] = None,
    ) -> Optional[TrustOverride]:
        host = normalise_domain(domain)
        row = await self._db.fetchone(
            "SELECT * FROM trust_overrides"
            " WHERE owner_key_id = ? AND domain = ?",
            (owner_key_id or "", host),
        )
        return self._row_to_override(row) if row else None

    async def set_override(
        self, domain: str, score: float, *, reason: str = "",
        owner_key_id: Optional[str] = None, now: Optional[float] = None,
    ) -> TrustScore:
        """Pin a domain to a manual score. Observations keep accumulating."""
        host = normalise_domain(domain)
        value = float(score)
        if not 0.0 <= value <= 1.0:
            raise MemoryValidationError(
                "score must be between 0.0 and 1.0",
                details={"received": score},
            )
        observed = self._clock() if now is None else float(now)
        owner = owner_key_id or ""
        await self._db.execute(
            "INSERT INTO trust_overrides("
            " owner_key_id, domain, score, reason, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(owner_key_id, domain) DO UPDATE SET"
            "  score = excluded.score, reason = excluded.reason,"
            "  updated_at = excluded.updated_at",
            (owner, host, value, str(reason or "")[:500], observed, observed),
        )
        return await self.get(host, owner_key_id=owner)

    async def clear_override(
        self, domain: str, *, owner_key_id: Optional[str] = None,
    ) -> bool:
        host = normalise_domain(domain)
        owner = owner_key_id or ""
        row = await self._db.fetchone(
            "SELECT 1 AS present FROM trust_overrides"
            " WHERE owner_key_id = ? AND domain = ?",
            (owner, host),
        )
        if row is None:
            return False
        await self._db.execute(
            "DELETE FROM trust_overrides WHERE owner_key_id = ? AND domain = ?",
            (owner, host),
        )
        return True

    async def overrides(
        self, *, owner_key_id: Optional[str] = None, limit: int = 200,
    ) -> List[TrustOverride]:
        rows = await self._db.fetchall(
            "SELECT * FROM trust_overrides WHERE owner_key_id = ?"
            " ORDER BY updated_at DESC LIMIT ?",
            (owner_key_id or "", max(1, min(int(limit), 500))),
        )
        return [self._row_to_override(row) for row in rows]

    async def top(
        self, *, owner_key_id: Optional[str] = None, limit: int = 20,
        min_interactions: int = 1,
    ) -> List[TrustScore]:
        owner = owner_key_id or ""
        cap = max(1, min(int(limit), 200))
        rows = await self._db.fetchall(
            "SELECT * FROM memory_domain_trust"
            " WHERE owner_key_id = ? AND interactions >= ?"
            " ORDER BY (alpha / (alpha + beta)) DESC, interactions DESC LIMIT ?",
            (owner, max(1, int(min_interactions)), 200),
        )
        scores = {str(row["domain"]): self._row_to_score(row) for row in rows}
        for override in await self.overrides(owner_key_id=owner, limit=200):
            base = scores.get(override.domain) or TrustScore(
                domain=override.domain,
                score=self._prior_alpha / (self._prior_alpha + self._prior_beta),
                alpha=self._prior_alpha,
                beta=self._prior_beta,
                known=False,
            )
            scores[override.domain] = replace(
                base, score=override.score, known=True, overridden=True)
        ordered = sorted(
            scores.values(),
            key=lambda item: (item.score, item.interactions),
            reverse=True,
        )
        return ordered[:cap]

    async def distribution(
        self, *, owner_key_id: Optional[str] = None
    ) -> Dict[str, int]:
        rows = await self._db.fetchall(
            "SELECT alpha, beta FROM memory_domain_trust WHERE owner_key_id = ?",
            (owner_key_id or "",),
        )
        buckets = {"0.0-0.2": 0, "0.2-0.4": 0, "0.4-0.6": 0,
                   "0.6-0.8": 0, "0.8-1.0": 0}
        for row in rows:
            alpha = float(row["alpha"])
            beta = float(row["beta"])
            score = alpha / (alpha + beta) if alpha + beta else 0.5
            if score < 0.2:
                buckets["0.0-0.2"] += 1
            elif score < 0.4:
                buckets["0.2-0.4"] += 1
            elif score < 0.6:
                buckets["0.4-0.6"] += 1
            elif score < 0.8:
                buckets["0.6-0.8"] += 1
            else:
                buckets["0.8-1.0"] += 1
        return buckets

    async def forget(self, *, owner_key_id: Optional[str] = None) -> int:
        owner = owner_key_id or ""
        row = await self._db.fetchone(
            "SELECT COUNT(*) AS n FROM memory_domain_trust WHERE owner_key_id = ?",
            (owner,),
        )
        count = int(row["n"]) if row else 0
        await self._db.execute(
            "DELETE FROM memory_domain_trust WHERE owner_key_id = ?", (owner,))
        await self._db.execute(
            "DELETE FROM trust_overrides WHERE owner_key_id = ?", (owner,))
        await self._db.execute(
            "DELETE FROM trust_edges WHERE owner_key_id = ?", (owner,))
        return count

    def _row_to_score(self, row: Any) -> TrustScore:
        alpha = float(row["alpha"])
        beta = float(row["beta"])
        return TrustScore(
            domain=str(row["domain"]),
            score=alpha / (alpha + beta) if alpha + beta else 0.5,
            alpha=alpha,
            beta=beta,
            interactions=int(row["interactions"]),
            verified=int(row["verified"]),
            components={
                "accuracy": float(row["accuracy"]),
                "freshness": float(row["freshness"]),
                "consistency": float(row["consistency"]),
                "corroboration": float(row["corroboration"]),
            },
            last_updated=float(row["last_updated"]),
        )

    def _row_to_override(self, row: Any) -> TrustOverride:
        return TrustOverride(
            domain=str(row["domain"]),
            score=float(row["score"]),
            reason=str(row["reason"] or ""),
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
        )


__all__ = [
    "COMPONENT_ALPHA",
    "OUTCOMES",
    "TrustOverride",
    "TrustScore",
    "TrustStore",
    "normalise_domain",
]
