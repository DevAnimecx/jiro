"""HTTP hooks that feed the memory layer without coupling it to routers.

Every function here is best-effort. A memory failure must never change the
status, body or latency contract of a search or scrape, so exceptions are
logged and swallowed at this boundary — the one place where that is the right
answer.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Sequence

from jiro.log import get_logger

log = get_logger("jiro.memory.hooks")


def _owner(request: Any) -> Optional[str]:
    context = getattr(request.state, "auth", None)
    return getattr(context, "key_id", None)


def _recorder(request: Any) -> Any:
    return getattr(request.app.state, "memory_recorder", None)


async def record_search(
    request: Any, *, query: str, engine: str, results: Sequence[Any] = (),
    duration_ms: float = 0.0, cached: bool = False, status: str = "ok",
    error_code: Optional[str] = None,
) -> None:
    recorder = _recorder(request)
    if recorder is None:
        return
    try:
        await recorder.record_search(
            query=query, engine=engine, results=results,
            duration_ms=duration_ms, cached=cached, status=status,
            owner_key_id=_owner(request), error_code=error_code,
        )
    except Exception:
        log.warning("search episode not recorded", exc_info=False)


def _payload_text(payload: Dict[str, Any]) -> str:
    content = payload.get("content")
    if isinstance(content, dict):
        return str(content.get("markdown") or content.get("text") or "")
    if isinstance(content, str):
        return content
    return ""


async def record_scrape(
    request: Any, *, url: str, payload: Dict[str, Any],
    duration_ms: float = 0.0,
) -> None:
    recorder = _recorder(request)
    if recorder is None:
        return
    try:
        await recorder.record_scrape(
            url=url,
            title=str(payload.get("title") or ""),
            content=_payload_text(payload),
            status_code=int(payload.get("status_code") or 200),
            duration_ms=duration_ms,
            owner_key_id=_owner(request),
            cached=bool(payload.get("cached")),
        )
    except Exception:
        log.warning("scrape episode not recorded", exc_info=False)


async def record_agent(
    request: Any, *, question: str, sources: Sequence[str] = (),
    duration_ms: float = 0.0, status: str = "ok", steps: int = 0,
) -> None:
    recorder = _recorder(request)
    if recorder is None:
        return
    try:
        await recorder.record_agent(
            question=question, sources=sources, duration_ms=duration_ms,
            status=status, owner_key_id=_owner(request), steps=steps,
        )
    except Exception:
        log.warning("agent episode not recorded", exc_info=False)


__all__ = ["record_agent", "record_scrape", "record_search"]
