"""Turn a parsed web query into concrete search calls and budgets.

The plan is deliberately inspectable: every query returns it, so a caller can
see how many results were requested, whether engines ran in parallel, and which
domain and time constraints were pushed down to the engine.
"""

from __future__ import annotations

from typing import Optional, Tuple

from jiro.query.config import WebQueryConfig
from jiro.query.schema import QueryPlan, SearchCall, WebQuerySpec


def _time_range(bound: Optional[Tuple[str, float]]) -> str:
    if bound is None:
        return "any"
    operator, days = bound
    if operator not in ("<", "<="):
        return "any"
    if days <= 1:
        return "day"
    if days <= 7:
        return "week"
    if days <= 31:
        return "month"
    if days <= 366:
        return "year"
    return "any"


def plan_query(
    spec: WebQuerySpec, config: Optional[WebQueryConfig] = None,
) -> QueryPlan:
    config = config or WebQueryConfig()
    raw_limit = spec.limit if spec.limit_explicit else config.default_limit
    limit = max(1, min(raw_limit, config.max_limit))
    # Ask for more than the page size: filtering by date, trust and domain
    # happens after the engine answers.
    num = min(100, max(10, limit * 3))
    fetch_top = min(config.fetch_top, limit)
    max_tokens = min(config.max_tokens, max(200, limit * 120))
    parallel = spec.engine == "auto" and config.parallel_engines > 1
    return QueryPlan(
        calls=[SearchCall(query=spec.topic, engine=spec.engine)],
        num=num,
        fetch_top=fetch_top,
        max_tokens=max_tokens,
        time_range=_time_range(spec.freshness_bound),
        include_domains=spec.domains(include=True),
        exclude_domains=spec.domains(include=False),
        parallel=parallel,
        num_engines=config.parallel_engines,
        order_by=spec.order_by,
        descending=spec.descending,
        limit=limit,
    )


__all__ = ["plan_query"]
