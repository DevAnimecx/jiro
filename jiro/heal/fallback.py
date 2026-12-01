"""Graceful degradation when a repair cannot be trusted.

The previous schema is never overwritten by a failed candidate. The attempt is
recorded as ``fallback`` with ``review_required`` so an operator can see what
broke and why the automatic repair declined to change anything.
"""

from __future__ import annotations

from typing import Optional

from jiro.heal.types import (
    HealFailure,
    HealOutcome,
    HealPatch,
    HealStatus,
    RepairCandidate,
    ScraperSchema,
    ValidationReport,
    new_patch_id,
    schema_diff,
)
from jiro.log import get_logger

log = get_logger("jiro.heal.fallback")


def fallback_patch(
    before: ScraperSchema,
    candidate: Optional[RepairCandidate],
    *,
    reason: str,
    failure: Optional[HealFailure] = None,
    report: Optional[ValidationReport] = None,
    now: float = 0.0,
) -> HealPatch:
    after = candidate.schema if candidate else before
    return HealPatch(
        id=new_patch_id(),
        scraper=before.name,
        status=HealStatus.FALLBACK,
        before=before,
        after=after,
        diff=schema_diff(before, after) if candidate else "",
        pass_rate=report.pass_rate if report else 0.0,
        sample_count=report.pages if report else 0,
        source=candidate.source if candidate else "none",
        error=reason[:500],
        review_required=True,
        created_at=now,
    )


def fallback_outcome(
    schema: ScraperSchema,
    *,
    message: str,
    failure: Optional[HealFailure] = None,
    patch: Optional[HealPatch] = None,
    report: Optional[ValidationReport] = None,
) -> HealOutcome:
    log.warning("scraper repair fell back", extra={
        "scraper": schema.name,
        "reason": message[:240],
        "failure": failure.kind.value if failure else None,
    })
    return HealOutcome(
        scraper=schema.name,
        status="fallback",
        message=message,
        failure=failure,
        patch=patch,
        schema=schema,
        report=report,
    )


__all__ = ["fallback_outcome", "fallback_patch"]
