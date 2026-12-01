"""Typed query, plan and result models for the web-as-database surface.

The envelope is deliberately small: every query returns ``facts``, ``sources``
and ``confidence``, whether it ran against one engine or several. A fact is a
sentence-level claim with the URL that supports it; a source carries the
domain-level trust and freshness used to rank it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

#: Projections accepted after SELECT. The envelope always contains facts,
#: sources and confidence; the rest are fact-level fields.
PROJECTIONS = (
    "facts",
    "sources",
    "confidence",
    "freshness",
    "trust",
    "domain",
    "url",
    "title",
    "snippet",
    "engine",
    "observed_at",
)

#: Fields usable in WHERE.
CONDITION_FIELDS = ("topic", "freshness", "trust", "domain", "engine")

#: Fields usable in ORDER BY.
ORDER_FIELDS = ("relevance", "freshness", "trust", "confidence")

COMPARISONS = ("=", "!=", "<", "<=", ">", ">=")

UNITS = {
    "s": "seconds",
    "sec": "seconds",
    "secs": "seconds",
    "second": "seconds",
    "seconds": "seconds",
    "m": "minutes",
    "min": "minutes",
    "mins": "minutes",
    "minute": "minutes",
    "minutes": "minutes",
    "h": "hours",
    "hr": "hours",
    "hrs": "hours",
    "hour": "hours",
    "hours": "hours",
    "d": "days",
    "day": "days",
    "days": "days",
    "w": "weeks",
    "week": "weeks",
    "weeks": "weeks",
    "mo": "months",
    "month": "months",
    "months": "months",
    "y": "years",
    "year": "years",
    "years": "years",
}

UNIT_SECONDS = {
    "seconds": 1.0,
    "minutes": 60.0,
    "hours": 3600.0,
    "days": 86400.0,
    "weeks": 604800.0,
    "months": 2592000.0,
    "years": 31536000.0,
}


@dataclass(frozen=True)
class Condition:
    field: str
    op: str
    value: Any


@dataclass(frozen=True)
class WebQuerySpec:
    """A parsed, validated query. No execution state lives here."""

    sql: str
    topic: str
    select: Tuple[str, ...] = ("facts", "sources", "confidence")
    conditions: Tuple[Condition, ...] = ()
    order_by: str = "relevance"
    descending: bool = True
    limit: int = 10
    limit_explicit: bool = False
    engine: str = "auto"

    def bound(self, field_name: str) -> Optional[Tuple[str, float]]:
        for condition in self.conditions:
            if condition.field == field_name and condition.op in COMPARISONS:
                return condition.op, float(condition.value)
        return None

    def domains(self, include: bool) -> List[str]:
        op = "in" if include else "not in"
        for condition in self.conditions:
            if condition.field == "domain" and condition.op == op:
                return list(condition.value)
        return []

    @property
    def freshness_bound(self) -> Optional[Tuple[str, float]]:
        return self.bound("freshness")

    @property
    def trust_bound(self) -> Optional[Tuple[str, float]]:
        return self.bound("trust")


class SearchCall(BaseModel):
    query: str
    engine: str = "auto"


class QueryPlan(BaseModel):
    calls: List[SearchCall]
    num: int
    fetch_top: int
    max_tokens: int
    time_range: str = "any"
    include_domains: List[str] = Field(default_factory=list)
    exclude_domains: List[str] = Field(default_factory=list)
    parallel: bool = False
    num_engines: int = 3
    order_by: str = "relevance"
    descending: bool = True
    limit: int = 10


class SourceRef(BaseModel):
    id: str
    url: str
    domain: str = ""
    title: str = ""
    engine: str = ""
    trust: Optional[float] = None
    trust_known: bool = False
    freshness_days: Optional[float] = None


class Fact(BaseModel):
    id: str
    text: str
    kind: str = "fact"
    source_ids: List[str] = Field(default_factory=list)
    sources: List[str] = Field(default_factory=list)
    confidence: float = 0.0
    trust: Optional[float] = None
    trust_known: bool = False
    freshness_days: Optional[float] = None
    domain: str = ""
    engine: str = ""
    url: str = ""
    title: str = ""
    snippet: str = ""
    observed_at: Optional[str] = None


class WebQueryResult(BaseModel):
    sql: str = ""
    query: str = ""
    facts: List[Fact] = Field(default_factory=list)
    sources: List[SourceRef] = Field(default_factory=list)
    confidence: float = 0.0
    plan: Optional[QueryPlan] = None
    diagnostics: Dict[str, Any] = Field(default_factory=dict)
    gaps: List[str] = Field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return self.model_dump()


__all__ = [
    "COMPARISONS",
    "CONDITION_FIELDS",
    "Condition",
    "Fact",
    "ORDER_FIELDS",
    "PROJECTIONS",
    "QueryPlan",
    "SearchCall",
    "SourceRef",
    "UNIT_SECONDS",
    "UNITS",
    "WebQueryResult",
    "WebQuerySpec",
]
