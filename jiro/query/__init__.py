"""Web-as-database: query the web with a restricted SQL-like language.

``SELECT facts, sources, confidence FROM web WHERE topic = '...'`` runs one or
more engine searches, filters by domain, freshness and the T4 trust graph, and
returns sentence-level facts where every fact carries the URL that supports it.
"""

from __future__ import annotations

from jiro._lazy import lazy_exports

_CFG = "jiro.query.config"
_ERR = "jiro.query.errors"
_EXEC = "jiro.query.executor"
_PARSER = "jiro.query.parser"
_PLANNER = "jiro.query.planner"
_SCHEMA = "jiro.query.schema"
_SERVICE = "jiro.query.service"

lazy_exports(globals(), {
    "WebQueryConfig": _CFG,
    "web_query_config": _CFG,
    "WebQueryDisabledError": _ERR,
    "WebQueryError": _ERR,
    "WebQueryParseError": _ERR,
    "WebQueryExecutor": _EXEC,
    "parse": _PARSER,
    "parse_many": _PARSER,
    "tokenize": _PARSER,
    "plan_query": _PLANNER,
    "Fact": _SCHEMA,
    "QueryPlan": _SCHEMA,
    "SourceRef": _SCHEMA,
    "WebQueryResult": _SCHEMA,
    "WebQuerySpec": _SCHEMA,
    "build_web_query_executor": _SERVICE,
})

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
