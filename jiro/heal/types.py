"""Domain types for self-healing scrapers.

A schema is a small, serialisable description of where a field lives in a
page: a container selector plus one selector per field. Keeping it as data
(not Python code) is what makes a repair safe to validate, diff, store and roll
back.
"""

from __future__ import annotations

import difflib
import json
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


def new_patch_id() -> str:
    return f"hlp_{uuid.uuid4().hex[:16]}"


class FailureKind(str, Enum):
    SELECTOR_MISSING = "selector_missing"
    LAYOUT_SHIFT = "layout_shift"
    SCHEMA_MISMATCH = "schema_mismatch"
    BLOCKED = "blocked"
    UNKNOWN = "unknown"


class HealStatus(str, Enum):
    APPLIED = "applied"
    FALLBACK = "fallback"
    DRY_RUN = "dry_run"


@dataclass(frozen=True)
class FieldSelector:
    """One field: a CSS selector and how to read its value."""

    selector: str
    attr: str = "text"
    many: bool = False
    required: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "selector": self.selector,
            "attr": self.attr,
            "many": self.many,
            "required": self.required,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "FieldSelector":
        if isinstance(raw, str):
            return cls(selector=raw)
        if not isinstance(raw, dict):
            raise ValueError("field selector must be a string or an object")
        selector = str(raw.get("selector") or "").strip()
        if not selector:
            raise ValueError("field selector is empty")
        return cls(
            selector=selector,
            attr=str(raw.get("attr") or "text"),
            many=bool(raw.get("many", False)),
            required=bool(raw.get("required", True)),
        )


@dataclass(frozen=True)
class ScraperSchema:
    """The healable part of one scraper's configuration."""

    name: str
    version: int = 1
    container: Optional[str] = None
    fields: Dict[str, FieldSelector] = field(default_factory=dict)
    url_pattern: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "container": self.container,
            "fields": {key: value.to_dict()
                       for key, value in sorted(self.fields.items())},
            "url_pattern": self.url_pattern,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)

    @classmethod
    def from_dict(cls, raw: Any) -> "ScraperSchema":
        if isinstance(raw, str):
            raw = json.loads(raw)
        if not isinstance(raw, dict):
            raise ValueError("schema must be an object")
        name = str(raw.get("name") or "").strip()
        if not name:
            raise ValueError("schema name is required")
        fields_raw = raw.get("fields") or {}
        if not isinstance(fields_raw, dict):
            raise ValueError("schema fields must be an object")
        fields = {
            str(key): FieldSelector.from_dict(value)
            for key, value in fields_raw.items()
        }
        if not fields:
            raise ValueError("schema needs at least one field")
        container = raw.get("container")
        return cls(
            name=name,
            version=int(raw.get("version") or 1),
            container=str(container).strip() if container else None,
            fields=fields,
            url_pattern=str(raw.get("url_pattern") or ""),
            created_at=float(raw.get("created_at") or 0.0),
            updated_at=float(raw.get("updated_at") or 0.0),
        )

    @property
    def selectors(self) -> Dict[str, str]:
        return {key: value.selector for key, value in self.fields.items()}

    def with_fields(
        self, fields: Dict[str, FieldSelector], *,
        container: Optional[str] = None, version: Optional[int] = None,
    ) -> "ScraperSchema":
        return ScraperSchema(
            name=self.name,
            version=self.version + 1 if version is None else version,
            container=self.container if container is None else container,
            fields=fields,
            url_pattern=self.url_pattern,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )


def schema_diff(before: ScraperSchema, after: ScraperSchema) -> str:
    """A bounded, human-readable before/after diff for the log."""
    left = json.dumps(before.to_dict(), indent=2, sort_keys=True).splitlines()
    right = json.dumps(after.to_dict(), indent=2, sort_keys=True).splitlines()
    lines = difflib.unified_diff(
        left, right, fromfile=f"{before.name}@v{before.version}",
        tofile=f"{after.name}@v{after.version}", lineterm="",
    )
    out = "\n".join(lines)
    return out[:8_000] + ("\n... (truncated)" if len(out) > 8_000 else "")


@dataclass(frozen=True)
class HealSample:
    html: str
    url: str = ""
    captured_at: float = 0.0


@dataclass(frozen=True)
class HealFailure:
    kind: FailureKind
    scraper: str
    detail: str
    missing_fields: List[str] = field(default_factory=list)
    status_code: Optional[int] = None

    @property
    def healable(self) -> bool:
        return self.kind not in (FailureKind.BLOCKED, FailureKind.UNKNOWN)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind.value,
            "scraper": self.scraper,
            "detail": self.detail,
            "missing_fields": list(self.missing_fields),
            "status_code": self.status_code,
            "healable": self.healable,
        }


@dataclass(frozen=True)
class ValidationReport:
    passed: bool
    pass_rate: float
    pages: int
    passed_pages: int
    failures: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "passed": self.passed,
            "pass_rate": self.pass_rate,
            "pages": self.pages,
            "passed_pages": self.passed_pages,
            "failures": list(self.failures),
        }


@dataclass(frozen=True)
class RepairCandidate:
    schema: ScraperSchema
    source: str = "heuristic"
    rationale: str = ""
    changed_fields: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class HealPatch:
    id: str
    scraper: str
    status: HealStatus
    before: ScraperSchema
    after: ScraperSchema
    diff: str = ""
    pass_rate: float = 0.0
    sample_count: int = 0
    source: str = "heuristic"
    error: Optional[str] = None
    review_required: bool = False
    created_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "scraper": self.scraper,
            "status": self.status.value,
            "before": self.before.to_dict(),
            "after": self.after.to_dict(),
            "diff": self.diff,
            "pass_rate": self.pass_rate,
            "sample_count": self.sample_count,
            "source": self.source,
            "error": self.error,
            "review_required": self.review_required,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class HealOutcome:
    scraper: str
    status: str                      # healthy | applied | fallback | skipped
    message: str = ""
    failure: Optional[HealFailure] = None
    patch: Optional[HealPatch] = None
    schema: Optional[ScraperSchema] = None
    report: Optional[ValidationReport] = None

    @property
    def changed(self) -> bool:
        return self.status == "applied"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "scraper": self.scraper,
            "status": self.status,
            "message": self.message,
            "failure": self.failure.to_dict() if self.failure else None,
            "patch": self.patch.to_dict() if self.patch else None,
            "schema": self.schema.to_dict() if self.schema else None,
            "report": self.report.to_dict() if self.report else None,
        }


__all__ = [
    "FailureKind",
    "FieldSelector",
    "HealFailure",
    "HealOutcome",
    "HealPatch",
    "HealSample",
    "HealStatus",
    "RepairCandidate",
    "ScraperSchema",
    "ValidationReport",
    "new_patch_id",
    "schema_diff",
]
