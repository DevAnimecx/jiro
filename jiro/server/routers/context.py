"""Context endpoint: one call that searches, reads and fits a token budget."""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator, model_validator

from jiro.auth import AuthContext
from jiro.context import build_context
from jiro.errors import EngineError
from jiro.server.deps import (
    get_client,
    get_orchestrator,
    record_usage,
    require_feature,
)

router = APIRouter(tags=["search"])


class ContextRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    token_budget: int = Field(
        4000, ge=200, le=100_000,
        description="Maximum tokens for the assembled context",
    )
    max_sources: int = Field(8, ge=1, le=20)
    engine: str = Field("auto", description="auto | google | bing | ...")
    type: str = Field(
        "web", description="web | news | images | videos | shopping | places",
    )
    location: str = Field("us")
    language: str = Field("en")
    fetch_pages: bool = Field(
        True, description="Read the top results instead of using snippets only",
    )
    max_fetch: int = Field(5, ge=0, le=10, description="Pages to read at most")
    fresh_days: Optional[int] = Field(
        None, ge=1, le=3650,
        description="Only keep results dated within this many days",
    )
    include_domains: Optional[List[str]] = None
    exclude_domains: Optional[List[str]] = None
    start_date: Optional[str] = Field(None, description="YYYY-MM-DD")
    end_date: Optional[str] = Field(None, description="YYYY-MM-DD")

    @field_validator("query")
    @classmethod
    def _strip_query(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("query must not be blank")
        return value

    @field_validator("start_date", "end_date")
    @classmethod
    def _iso_date(cls, value: Optional[str]) -> Optional[str]:
        if value in (None, ""):
            return None
        datetime.strptime(value, "%Y-%m-%d")
        return value

    @model_validator(mode="after")
    def _ordered_window(self) -> "ContextRequest":
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date must not be after end_date")
        return self


@router.post(
    "/context",
    summary="Search and shape the web to a token budget",
    response_model=None,
)
async def context(
    request: Request,
    body: ContextRequest,
    ctx: AuthContext = Depends(require_feature("basic_search")),
    orchestrator: Any = Depends(get_orchestrator),
    client: Any = Depends(get_client),
) -> Dict[str, Any]:
    """Search, optionally read the top pages, and return a sized, cited block.

    The response is one ``context`` string an agent can paste into a prompt,
    plus per-source metadata and the budget accounting. ``fetch_pages=false``
    uses search snippets only and makes no request to the result pages.
    """
    request.state.auth = ctx
    started = time.perf_counter()
    try:
        payload = await build_context(
            body.query,
            orchestrator=orchestrator,
            client=client,
            token_budget=body.token_budget,
            max_sources=body.max_sources,
            engine=body.engine,
            search_type=body.type,
            location=body.location,
            language=body.language,
            fetch_pages=body.fetch_pages,
            max_fetch=body.max_fetch,
            fresh_days=body.fresh_days,
            include_domains=body.include_domains,
            exclude_domains=body.exclude_domains,
            start_date=body.start_date,
            end_date=body.end_date,
        )
    except EngineError as exc:
        await record_usage(
            request, endpoint="/context", status=exc.status_code,
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
            engine=body.engine, query=body.query,
        )
        raise

    await record_usage(
        request, endpoint="/context", status=200,
        latency_ms=payload.get("latency_ms", 0.0),
        engine=payload.get("search", {}).get("engine"),
        query=body.query,
        cached=payload.get("search", {}).get("cached", False),
    )
    return payload
