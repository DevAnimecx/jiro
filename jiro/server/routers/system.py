"""System endpoints: /health, /engines, /metrics."""

from __future__ import annotations

import time
from typing import Any, Dict

from fastapi import APIRouter, Depends, Request

from jiro import __version__
from jiro.server.deps import get_cache, get_orchestrator

router = APIRouter(tags=["system"])

_STARTED_AT = time.time()


@router.get("/", summary="Service index")
async def index(request: Request) -> Dict[str, Any]:
    return {
        "name": "Jiro Search API",
        "version": __version__,
        "tagline": "One API. 9 search engines. 12 social platforms. AI-powered. Self-hosted, MIT.",
        "license": "MIT",
        "links": {
            "docs": "/docs",
            "redoc": "/redoc",
            "openapi": "/openapi.json",
            "health": "/health",
            "metrics": "/metrics",
            "github": "https://github.com/DevAnimecx/jiro",
            "pypi": "https://pypi.org/project/jirosearch/",
        },
        "engines": [
            "google", "bing", "brave", "duckduckgo", "youtube",
            "amazon", "ebay", "yandex", "baidu",
        ],
        "social_platforms": [
            "reddit", "twitter", "youtube", "linkedin", "tiktok",
            "instagram", "facebook", "threads", "hackernews",
            "bluesky", "telegram", "pinterest",
        ],
        "endpoints": {
            "search": "GET /search?q=query&engine=google",
            "scrape": "POST /scrape",
            "social": "POST /social",
            "ai_search": "POST /ai/search",
            "smart": "POST /v1/smart",
            "analytics": "GET /analytics",
        },
    }


@router.get("/health", summary="Health check")
async def health(request: Request, cache: Any = Depends(get_cache)) -> Dict[str, Any]:
    """One health document: dependencies, per-engine observed success and canary.

    This is the route container orchestration should probe. It never issues an
    upstream search; the canary does that on its own interval, and its last
    result is reported here. That keeps the probe cheap and keeps the probe
    itself from being the thing that gets rate limited.
    """
    settings = request.app.state.settings
    db = request.app.state.db
    out: Dict[str, Any] = {
        "status": "ok",
        "version": __version__,
        "uptime_seconds": round(time.time() - _STARTED_AT, 1),
    }

    try:
        await db.fetchone("SELECT 1")
        out["database"] = "ok"
    except Exception as exc:
        out["database"] = "unavailable"
        out["database_error"] = str(exc)[:200]
        out["status"] = "degraded"

    try:
        out["cache"] = await cache.stats()
    except Exception:
        out["cache"] = "unavailable"
        out["status"] = "degraded"

    orchestrator = getattr(request.app.state, "orchestrator", None)
    engines: Dict[str, Any] = {}
    if orchestrator is not None:
        names = list(settings.engines) or list(orchestrator.registry.names())
        engines = orchestrator.health.snapshot(names)
        # An engine with an open breaker is a fallback, not an outage: the API
        # still answers. It only degrades overall health when there is nothing
        # left to fall back to.
        if engines and all(s["state"] == "open" for s in engines.values()):
            out["status"] = "degraded"
            out["engines_note"] = (
                "every configured engine has an open breaker; requests are still attempted")
    out["engines"] = engines
    out["engines_configured"] = settings.engines

    canary = getattr(request.app.state, "canary", None)
    if canary is not None:
        out["canary"] = canary.status()

    return out


@router.get("/engines", summary="List supported engines & types")
async def engines(orchestrator: Any = Depends(get_orchestrator)) -> Dict[str, Any]:
    return {"engines": await orchestrator.engines_info()}


@router.get("/metrics", summary="Prometheus-style metrics")
async def metrics(request: Request) -> str:
    db = request.app.state.db
    usage = await db.usage_summary()
    stats = await request.app.state.cache.stats()
    lines = [
        "# HELP jiro_requests_total Total API requests served.",
        "# TYPE jiro_requests_total counter",
        f'jiro_requests_total{{}} {usage.get("requests", 0)}',
        "# HELP jiro_cache_entries Number of cache entries.",
        "# TYPE jiro_cache_entries gauge",
        f'jiro_cache_entries{{}} {stats.get("entries", 0)}',
        "# HELP jiro_tokens_total Tokens consumed via LLM.",
        "# TYPE jiro_tokens_total counter",
        f'jiro_tokens_total{{}} {usage.get("tokens_in", 0) + usage.get("tokens_out", 0)}',
        "# HELP jiro_uptime_seconds Process uptime.",
        "# TYPE jiro_uptime_seconds gauge",
        f'jiro_uptime_seconds{{}} {round(time.time() - _STARTED_AT, 1)}',
    ]
    # per-engine success/failure counters (in-memory, since server start)
    registry = request.app.state.scraper_client
    for engine in sorted(getattr(registry.breaker, "_failures", {})):
        lines.append(f'jiro_engine_failures{{engine="{engine}"}} '
                     f'{registry.breaker._failures.get(engine, 0)}')
    if hasattr(registry.breaker, "_open_until"):
        for engine, until in registry.breaker._open_until.items():
            lines.append(f'jiro_engine_circuit_open{{engine="{engine}"}} 1')
    return "\n".join(lines) + "\n"
