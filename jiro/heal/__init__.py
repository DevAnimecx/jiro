"""Self-healing scrapers: detect a broken schema, repair it, validate it.

A repair is data, not code. The current schema lives in SQLite, every attempt
is an append-only patch with a before/after diff, and a candidate is accepted
only when it passes the configured share of sample pages. If it does not, the
previous schema stays active and the attempt is flagged for review.
"""

from __future__ import annotations

from jiro.heal.config import HealConfig
from jiro.heal.detector import detect_failure
from jiro.heal.errors import (
    HealConfigError,
    HealDisabled,
    HealError,
    HealNotFound,
    HealValidationError,
)
from jiro.heal.extract import extract_records
from jiro.heal.integration import HealableExtractor
from jiro.heal.manager import HealManager
from jiro.heal.registry import SchemaRegistry
from jiro.heal.repair import heuristic_repair, repair_schema
from jiro.heal.types import (
    FailureKind,
    FieldSelector,
    HealFailure,
    HealOutcome,
    HealPatch,
    HealSample,
    HealStatus,
    RepairCandidate,
    ScraperSchema,
    ValidationReport,
    new_patch_id,
    schema_diff,
)
from jiro.heal.validate import validate_schema

__all__ = [
    "FailureKind",
    "FieldSelector",
    "HealConfig",
    "HealConfigError",
    "HealDisabled",
    "HealError",
    "HealFailure",
    "HealManager",
    "HealNotFound",
    "HealOutcome",
    "HealPatch",
    "HealSample",
    "HealStatus",
    "HealValidationError",
    "HealableExtractor",
    "RepairCandidate",
    "SchemaRegistry",
    "ScraperSchema",
    "ValidationReport",
    "detect_failure",
    "extract_records",
    "heuristic_repair",
    "new_patch_id",
    "repair_schema",
    "schema_diff",
    "validate_schema",
]
