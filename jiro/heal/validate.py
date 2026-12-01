"""Validate a candidate schema against several pages before accepting it."""

from __future__ import annotations

from typing import Iterable, List, Sequence

from jiro.heal.extract import extract_records, missing_required
from jiro.heal.types import HealSample, ScraperSchema, ValidationReport

DEFAULT_MIN_PASS_RATE = 0.8


def validate_schema(
    schema: ScraperSchema,
    samples: Sequence[HealSample],
    *,
    min_pass_rate: float = DEFAULT_MIN_PASS_RATE,
) -> ValidationReport:
    """Run the schema on every sample; a page passes only if it yields records
    with every required field populated."""
    pages = list(samples)
    if not pages:
        return ValidationReport(
            passed=False, pass_rate=0.0, pages=0, passed_pages=0,
            failures=["no sample pages available"])

    failures: List[str] = []
    passed = 0
    for index, sample in enumerate(pages, start=1):
        try:
            records = extract_records(sample.html, schema)
        except Exception as exc:
            failures.append(f"page {index}: selector error: {str(exc)[:160]}")
            continue
        if not records:
            failures.append(f"page {index}: no records")
            continue
        missing = missing_required(records[0], schema)
        if missing:
            failures.append(
                f"page {index}: missing {', '.join(missing)}")
            continue
        passed += 1

    rate = round(passed / len(pages), 4)
    return ValidationReport(
        passed=rate >= min_pass_rate,
        pass_rate=rate,
        pages=len(pages),
        passed_pages=passed,
        failures=failures,
    )


def validate_pages(
    schema: ScraperSchema, html_pages: Iterable[str], *,
    min_pass_rate: float = DEFAULT_MIN_PASS_RATE,
) -> ValidationReport:
    return validate_schema(
        schema,
        [HealSample(html=html) for html in html_pages],
        min_pass_rate=min_pass_rate,
    )


__all__ = [
    "DEFAULT_MIN_PASS_RATE",
    "validate_pages",
    "validate_schema",
]
