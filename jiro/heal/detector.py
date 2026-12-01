"""Detect the failure modes a selector repair can address."""

from __future__ import annotations

from typing import Optional

from jiro.heal.extract import (
    extract_records,
    missing_required,
    parse_html,
    selector_matches,
)
from jiro.heal.types import FailureKind, HealFailure, ScraperSchema

_BLOCKED_STATUS = {401, 403, 407, 429}
_SERVER_STATUS = {500, 502, 503, 504}


def _error_text(error: Optional[BaseException]) -> str:
    return str(error or "").strip().lower()


def detect_failure(
    scraper: str,
    html: str,
    schema: ScraperSchema,
    *,
    error: Optional[BaseException] = None,
    status_code: Optional[int] = None,
    min_records: int = 1,
) -> Optional[HealFailure]:
    """Return the first failure that warrants a repair, or ``None``.

    Blocked and server-side failures are reported but marked non-healable: a
    selector rewrite cannot fix a CAPTCHA or a 503.
    """
    if status_code in _BLOCKED_STATUS:
        return HealFailure(
            kind=FailureKind.BLOCKED, scraper=scraper,
            detail=f"HTTP {status_code}: the site refused the request",
            status_code=status_code)
    if status_code in _SERVER_STATUS:
        return HealFailure(
            kind=FailureKind.UNKNOWN, scraper=scraper,
            detail=f"HTTP {status_code}: upstream error, not a layout change",
            status_code=status_code)

    message = _error_text(error)
    if any(token in message for token in (
            "selector", "not found", "no element", "missing field")):
        return HealFailure(
            kind=FailureKind.SELECTOR_MISSING, scraper=scraper,
            detail=str(error)[:300])

    try:
        records = extract_records(html, schema)
    except Exception as exc:  # malformed selector or malformed DOM
        return HealFailure(
            kind=FailureKind.SCHEMA_MISMATCH, scraper=scraper,
            detail=f"schema could not be applied: {str(exc)[:240]}")

    if len(records) >= min_records:
        missing = missing_required(records[0], schema)
        if missing:
            return HealFailure(
                kind=FailureKind.SCHEMA_MISMATCH, scraper=scraper,
                detail=f"required field(s) empty: {', '.join(missing)}",
                missing_fields=missing)
        return None

    if schema.container and selector_matches(html, schema.container):
        return HealFailure(
            kind=FailureKind.LAYOUT_SHIFT, scraper=scraper,
            detail=(
                f"container '{schema.container}' still matches but no record "
                "could be extracted"),
        )

    # If the container is gone but the page is clearly a result page, this is a
    # layout shift too; otherwise call it a missing selector.
    kind = FailureKind.SELECTOR_MISSING
    detail = "no records matched the schema"
    if schema.container:
        tree = parse_html(html)
        if tree.css("article, li, div[class]"):
            kind = FailureKind.LAYOUT_SHIFT
            detail = f"container '{schema.container}' is gone"
    return HealFailure(kind=kind, scraper=scraper, detail=detail)


__all__ = ["detect_failure"]
