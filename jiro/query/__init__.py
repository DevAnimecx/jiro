"""Web-as-database: query the web with a restricted SQL-like language.

``SELECT facts, sources, confidence FROM web WHERE topic = '...'`` runs one or
more engine searches, filters by domain, freshness and the T4 trust graph, and
returns sentence-level facts where every fact carries the URL that supports it.
"""

from __future__ import annotations

from jiro.query.config import WebQueryConfig, web_query_config
from jiro.query.errors import (
    WebQueryDisabledError,
    WebQueryError,
    WebQueryParseError,
)
from jiro.query.executor import WebQueryExecutor
from jiro.query.parser import parse, parse_many, tokenize
from jiro.query.planner import plan_query
from jiro.query.schema import (
    Fact,
    QueryPlan,
    SourceRef,
    WebQueryResult,
    WebQuerySpec,
)
from jiro.query.service import build_web_query_executor

__all__ = [
    "Fact",
    "QueryPlan",
    "SourceRef",
    "WebQueryConfig",
    "WebQueryDisabledError",
    "WebQueryError",
    "WebQueryExecutor",
    "WebQueryParseError",
    "WebQueryResult",
    "WebQuerySpec",
    "build_web_query_executor",
    "parse",
    "parse_many",
    "plan_query",
    "tokenize",
    "web_query_config",
]
