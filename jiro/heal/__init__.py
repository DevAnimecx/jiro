"""Self-healing scrapers: detect a broken schema, repair it, validate it.

A repair is data, not code. The current schema lives in SQLite, every attempt
is an append-only patch with a before/after diff, and a candidate is accepted
only when it passes the configured share of sample pages. If it does not, the
previous schema stays active and the attempt is flagged for review.
"""

from __future__ import annotations

from jiro._lazy import lazy_exports

_CFG = "jiro.heal.config"
_DETECT = "jiro.heal.detector"
_ERR = "jiro.heal.errors"
_EXTRACT = "jiro.heal.extract"
_INTEGRATION = "jiro.heal.integration"
_MANAGER = "jiro.heal.manager"
_REGISTRY = "jiro.heal.registry"
_REPAIR = "jiro.heal.repair"
_TYPES = "jiro.heal.types"
_VALIDATE = "jiro.heal.validate"

lazy_exports(globals(), {
    "HealConfig": _CFG,
    "detect_failure": _DETECT,
    "HealConfigError": _ERR,
    "HealDisabled": _ERR,
    "HealError": _ERR,
    "HealNotFound": _ERR,
    "HealValidationError": _ERR,
    "extract_records": _EXTRACT,
    "HealableExtractor": _INTEGRATION,
    "HealManager": _MANAGER,
    "SchemaRegistry": _REGISTRY,
    "heuristic_repair": _REPAIR,
    "repair_schema": _REPAIR,
    "FailureKind": _TYPES,
    "FieldSelector": _TYPES,
    "HealFailure": _TYPES,
    "HealOutcome": _TYPES,
    "HealPatch": _TYPES,
    "HealSample": _TYPES,
    "HealStatus": _TYPES,
    "RepairCandidate": _TYPES,
    "ScraperSchema": _TYPES,
    "ValidationReport": _TYPES,
    "new_patch_id": _TYPES,
    "schema_diff": _TYPES,
    "validate_schema": _VALIDATE,
})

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
