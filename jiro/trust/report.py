"""Ranked trust reports with honest confidence intervals.

The point of a confidence interval here is to stop a domain with two
interactions from outranking one with two hundred. The interval is the normal
approximation to the Beta posterior; it widens as evidence shrinks. A manual
override is a decision, not a sample, so it reports a zero-width interval and
says so.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from statistics import NormalDist
from typing import Any, Dict, List, Optional

from jiro.memory.trust import TrustOverride, TrustScore, TrustStore

#: Two-sided 95% normal quantile.
Z_95 = NormalDist().inv_cdf(0.975)


def beta_interval(
    alpha: float, beta: float, *, z: float = Z_95
) -> tuple[float, float]:
    """Normal-approximation interval for a Beta posterior mean."""
    total = float(alpha) + float(beta)
    if total <= 0:
        return 0.0, 1.0
    mean = float(alpha) / total
    variance = (float(alpha) * float(beta)) / (
        total * total * (total + 1.0)
    )
    half = z * math.sqrt(max(0.0, variance))
    return max(0.0, mean - half), min(1.0, mean + half)


@dataclass(frozen=True)
class ReportEntry:
    rank: int
    domain: str
    score: float
    ci_low: float
    ci_high: float
    interactions: int
    verified: int = 0
    overridden: bool = False
    components: Optional[Dict[str, float]] = None
    last_updated: Optional[float] = None

    @property
    def interval(self) -> str:
        return f"{self.ci_low:.2f}\u2013{self.ci_high:.2f}"

    def to_dict(self) -> Dict[str, Any]:
        from jiro.memory.types import to_iso

        return {
            "rank": self.rank,
            "domain": self.domain,
            "score": round(self.score, 4),
            "confidence_interval": {
                "low": round(self.ci_low, 4),
                "high": round(self.ci_high, 4),
                "level": 0.95,
            },
            "interactions": self.interactions,
            "verified": self.verified,
            "overridden": self.overridden,
            "components": {
                name: round(value, 4)
                for name, value in (self.components or {}).items()
            },
            "last_updated": to_iso(self.last_updated),
        }


@dataclass(frozen=True)
class TrustReport:
    generated_at: float
    window_days: int
    entries: List[ReportEntry]
    total_domains: int
    prior: Dict[str, float]

    def to_dict(self) -> Dict[str, Any]:
        from jiro.memory.types import to_iso

        return {
            "generated_at": to_iso(self.generated_at),
            "window_days": self.window_days,
            "prior": self.prior,
            "total_domains": self.total_domains,
            "domains": [entry.to_dict() for entry in self.entries],
        }


async def build_report(
    store: TrustStore,
    *,
    owner_key_id: Optional[str] = None,
    limit: int = 10,
    days: int = 30,
    min_interactions: int = 1,
    now: Optional[float] = None,
) -> TrustReport:
    """Return the highest-trust domains for the recent window.

    ``days <= 0`` means all time. Overrides are always included when they were
    updated inside the window, even if the domain has no observations yet.
    """
    observed = time.time() if now is None else float(now)
    window = max(0, int(days))
    cutoff = observed - window * 86400.0 if window else None
    cap = max(1, min(int(limit), 100))

    scores = await store.top(
        owner_key_id=owner_key_id, limit=200,
        min_interactions=max(1, int(min_interactions)),
    )
    by_domain: Dict[str, TrustScore] = {score.domain: score for score in scores}
    overrides: Dict[str, TrustOverride] = {
        item.domain: item
        for item in await store.overrides(owner_key_id=owner_key_id, limit=500)
    }

    candidates: List[ReportEntry] = []
    for domain, score in by_domain.items():
        override = overrides.get(domain)
        if cutoff is not None:
            stamp = (
                override.updated_at if override is not None
                else score.last_updated
            )
            if stamp is None or float(stamp) < cutoff:
                continue
        if override is not None:
            low = high = override.score
        else:
            low, high = beta_interval(score.alpha, score.beta)
        candidates.append(ReportEntry(
            rank=0,
            domain=domain,
            score=override.score if override is not None else score.score,
            ci_low=low,
            ci_high=high,
            interactions=score.interactions,
            verified=score.verified,
            overridden=override is not None,
            components=dict(score.components),
            last_updated=(
                override.updated_at if override is not None
                else score.last_updated
            ),
        ))

    # An override for a domain with no posterior row is still a node.
    for domain, override in overrides.items():
        if domain in by_domain:
            continue
        if cutoff is not None and (
            override.updated_at is None
            or float(override.updated_at) < cutoff
        ):
            continue
        prior_score = await store.get(domain, owner_key_id=owner_key_id)
        candidates.append(ReportEntry(
            rank=0,
            domain=domain,
            score=override.score,
            ci_low=override.score,
            ci_high=override.score,
            interactions=prior_score.interactions,
            verified=prior_score.verified,
            overridden=True,
            components=dict(prior_score.components),
            last_updated=override.updated_at,
        ))

    candidates.sort(key=lambda item: (item.score, item.interactions),
                    reverse=True)
    entries = [
        ReportEntry(
            rank=index,
            domain=item.domain,
            score=item.score,
            ci_low=item.ci_low,
            ci_high=item.ci_high,
            interactions=item.interactions,
            verified=item.verified,
            overridden=item.overridden,
            components=item.components,
            last_updated=item.last_updated,
        )
        for index, item in enumerate(candidates[:cap], start=1)
    ]
    return TrustReport(
        generated_at=observed,
        window_days=window,
        entries=entries,
        total_domains=len(by_domain) + len(
            [domain for domain in overrides if domain not in by_domain]),
        prior=store.prior,
    )


__all__ = ["ReportEntry", "TrustReport", "beta_interval", "build_report"]
