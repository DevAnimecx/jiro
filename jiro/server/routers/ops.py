"""Operations endpoints: proxy status, proxy health check, CAPTCHA solving, config info."""

from __future__ import annotations

import base64
import time
from typing import Any, Dict

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse

from jiro.auth import AuthContext
from jiro.captcha import CaptchaSolver
from jiro.errors import JiroPermissionError
from jiro.server.deps import get_auth_context, record_usage
from jiro.telemetry import get_metrics

router = APIRouter(tags=["ops"])

# Deprecated: kept as a fallback list of configured engine names. Reachability
# is no longer probed with a bare GET — an HTTP 200 from google.com says nothing
# about whether search works, and a CAPTCHA wall returns 200.
ENGINE_BASE_URLS = {
    "google": "https://www.google.com",
    "bing": "https://www.bing.com",
    "duckduckgo": "https://duckduckgo.com",
    "brave": "https://search.brave.com",
    "youtube": "https://www.youtube.com",
    "amazon": "https://www.amazon.com",
    "ebay": "https://www.ebay.com",
    "yandex": "https://yandex.com",
    "baidu": "https://www.baidu.com",
}


@router.get("/health/engines", summary="Observed health of configured engines")
async def engine_health(request: Request, probe: bool = False) -> Dict[str, Any]:
    """Per-engine outcomes from real traffic and the canary.

    No network call by default: the tracker already knows what happened on the
    last 50 attempts, and the canary is what refreshes it on an idle instance.
    A bare GET to an engine's homepage used to be the probe and it was
    misleading — Google serves a CAPTCHA wall with HTTP 200, so the check
    reported "reachable" for an engine that could not answer a single query.

    Pass ``?probe=true`` to issue one real search per engine now. That is slow
    (one upstream request each) and is meant for debugging, not for a k8s
    liveness loop.
    """
    settings = request.app.state.settings
    orchestrator = getattr(request.app.state, "orchestrator", None)
    names = list(settings.engines) or list(ENGINE_BASE_URLS)

    observed = (
        orchestrator.health.snapshot(names) if orchestrator is not None else {}
    )
    probes: Dict[str, Any] = {}
    if probe:
        if orchestrator is None:
            return {"error": "orchestrator unavailable", "engines": []}
        probes = await orchestrator.health_check(live=True, timeout=15.0)

    results = []
    for name in names:
        item: Dict[str, Any] = {"engine": name, **observed.get(name, {})}
        if name in probes:
            item["probe"] = probes[name]
            item["reachable"] = probes[name].get("reachable")
            item["ok"] = probes[name].get("ok")
        results.append(item)

    if probe:
        healthy = sum(1 for r in results if r.get("ok"))
        observed_count = len(results)
    else:
        observed_items = [r for r in results if r.get("samples")]
        healthy = sum(
            1 for r in observed_items if (r.get("success_rate") or 0) >= 0.5
        )
        observed_count = len(observed_items)

    await record_usage(request, endpoint="/health/engines", status=200)
    return {
        "total": len(results),
        "observed": observed_count,
        "healthy": healthy,
        "probed": probe,
        "canary": (
            request.app.state.canary.status()
            if getattr(request.app.state, "canary", None) else None
        ),
        "engines": results,
    }


async def admin_or_open(request: Request,
                        ctx: AuthContext = Depends(get_auth_context)) -> AuthContext:
    """Require admin only when auth is enabled; open otherwise (local use)."""
    request.state.auth = ctx
    if request.app.state.settings.auth_enabled and ctx.record is None:
        raise JiroPermissionError("admin role required")
    if request.app.state.settings.auth_enabled and ctx.role != "admin":
        raise JiroPermissionError("admin role required")
    return ctx


@router.get("/proxy/status", summary="BYOK proxy configuration status")
async def proxy_status(
    request: Request,
    ctx: AuthContext = Depends(admin_or_open),
) -> Dict[str, Any]:
    client = request.app.state.scraper_client
    return {"proxy": client.proxies.info()}


@router.post("/proxy/health", summary="Check proxy connectivity (tests each endpoint)")
async def proxy_health_check(
    request: Request,
    ctx: AuthContext = Depends(admin_or_open),
) -> Dict[str, Any]:
    client = request.app.state.scraper_client
    pm = client.proxies
    urls = pm.configured_urls()
    if not urls:
        return {"endpoints": [], "message": "no proxies configured"}

    results = []
    for url in urls:
        start = time.perf_counter()
        try:
            async with httpx.AsyncClient(
                proxy=url, timeout=httpx.Timeout(10.0),
                follow_redirects=True,
            ) as test_client:
                resp = await test_client.get("https://httpbin.org/ip")
                latency_ms = round((time.perf_counter() - start) * 1000, 1)
                healthy = resp.status_code == 200
                results.append({
                    "endpoint": pm._redact(url),
                    "healthy": healthy,
                    "status_code": resp.status_code,
                    "latency_ms": latency_ms,
                })
        except Exception as exc:
            latency_ms = round((time.perf_counter() - start) * 1000, 1)
            results.append({
                "endpoint": pm._redact(url),
                "healthy": False,
                "error": str(exc)[:200],
                "latency_ms": latency_ms,
            })

    healthy_count = sum(1 for r in results if r["healthy"])
    await record_usage(request, endpoint="/proxy/health", status=200)
    return {
        "total": len(results),
        "healthy": healthy_count,
        "unhealthy": len(results) - healthy_count,
        "endpoints": results,
    }


@router.get("/captcha/status", summary="BYOK CAPTCHA solver status")
async def captcha_status(
    request: Request,
    ctx: AuthContext = Depends(admin_or_open),
) -> Dict[str, Any]:
    solver: CaptchaSolver = request.app.state.captcha
    return {
        "enabled": solver.enabled,
        "provider": solver.provider,
        "ready": solver.ready,
    }


@router.post("/captcha/solve", summary="Solve a CAPTCHA image (base64 in JSON body)")
async def captcha_solve(
    request: Request,
    body: Dict[str, Any],
    ctx: AuthContext = Depends(admin_or_open),
) -> Dict[str, Any]:
    solver: CaptchaSolver = request.app.state.captcha
    if not solver.ready:
        return {"error": "captcha solver not configured",
                "hint": "set scraping.captcha.enabled=true and provider/api_key"}
    b64 = body.get("image", "")
    if not b64:
        return {"error": "provide 'image' as base64"}
    try:
        data = base64.b64decode(b64)
    except Exception:
        return {"error": "invalid base64 image"}
    if len(data) > 2_000_000:
        return {"error": "image too large"}
    text = await solver.solve_image(data)
    await record_usage(request, endpoint="/captcha/solve", status=200)
    return {"solved": True, "text": text, "provider": solver.provider}


@router.get("/metrics", response_class=PlainTextResponse, summary="Prometheus metrics")
async def prometheus_metrics(request: Request) -> PlainTextResponse:
    metrics = get_metrics()
    content = metrics.render()
    return PlainTextResponse(content=content, media_type="text/plain; version=0.0.4; charset=utf-8")


_server_start_time = time.time()


@router.get("/health/live", summary="Liveness probe")
async def liveness() -> Dict[str, str]:
    return {"status": "alive"}


@router.get("/health/ready", summary="Readiness probe")
async def readiness(request: Request) -> Dict[str, str]:
    db = request.app.state.db
    try:
        await db.fetchone("SELECT 1")
        return {"status": "ready"}
    except Exception:
        return {"status": "not_ready"}
