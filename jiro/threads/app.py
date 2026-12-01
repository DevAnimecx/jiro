"""Composition helpers for research threads.

Keeps the server, CLI and MCP layers free of construction details. The only
coupling is a manager and one runtime handler, both injected explicitly.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from jiro.db import Database
from jiro.log import get_logger
from jiro.threads.config import ThreadConfig
from jiro.threads.errors import ThreadValidationError
from jiro.threads.manager import FetchFn, SearchFn, ThreadManager
from jiro.threads.state import ThreadRepository

log = get_logger("jiro.threads.app")

#: Runtime task type used to drive a thread in the background.
THREAD_TASK_TYPE = "research.thread"


def _search_adapter(orchestrator: Any) -> SearchFn:
    async def search(query: str, owner_key_id: Optional[str]) -> list[dict]:
        from jiro.models import SearchRequest

        result = await orchestrator.search(SearchRequest(q=query, num=8))
        return [item.model_dump() for item in result.organic_results]

    return search


def _fetch_adapter(fetcher: Any) -> FetchFn:
    async def fetch(url: str) -> Dict[str, Any]:
        outcome = await fetcher.fetch(url)
        payload = outcome.to_dict()
        payload["text"] = outcome.text
        return payload

    return fetch


def build_thread_manager(
    settings: Any,
    db: Database,
    *,
    orchestrator: Any = None,
    client: Any = None,
    runtime: Any = None,
    config: Optional[ThreadConfig] = None,
) -> Optional[ThreadManager]:
    """Build a manager, or return ``None`` when threads are disabled.

    Never raises. A bad config or an incomplete schema disables the feature and
    is logged; it must not stop the API from serving search.
    """
    try:
        resolved = config or ThreadConfig.from_settings(settings)
    except Exception as exc:
        log.error("invalid thread config; threads disabled", extra={
            "error": str(exc)[:300]})
        return None
    if not resolved.enabled:
        log.info("threads disabled by configuration")
        return None

    repo = ThreadRepository(db)
    search = _search_adapter(orchestrator) if orchestrator is not None else None
    fetch: Optional[FetchFn] = None
    if client is not None:
        try:
            from jiro.research.config import ResearchConfig
            from jiro.research.fetch import SourceFetcher

            fetch = _fetch_adapter(SourceFetcher(
                ResearchConfig.from_settings(settings), client))
        except Exception as exc:
            log.warning("thread fetcher unavailable; answers will use snippets",
                        extra={"error": str(exc)[:300]})
    return ThreadManager(
        db, repo=repo, config=resolved, search=search, fetch=fetch,
        runtime=runtime,
    )


async def prepare_thread_manager(manager: Optional[ThreadManager]) -> None:
    """Verify the schema once. Raises so the caller can disable the feature."""
    if manager is None:
        return
    try:
        await manager.repo.verify_schema()
    except Exception as exc:
        log.error("thread schema is incomplete; threads disabled", extra={
            "error": str(exc)[:300]})
        raise


async def thread_sweep_loop(manager: ThreadManager, *, interval: float) -> None:
    """Pick up queued or orphaned threads while the server is running.

    ``resume_incomplete`` is cheap when there is nothing to do (one indexed
    read), and it refuses to touch a thread whose runtime task is still live.
    ``interval <= 0`` disables the loop.
    """
    import asyncio

    if interval <= 0:
        return
    while True:
        await asyncio.sleep(interval)
        try:
            # A paused thread belongs to a startup pass, not to the periodic
            # sweep: the user asked for it to stop now, not to restart in 30s.
            await manager.resume_incomplete(include_paused=False)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            log.warning("thread sweep failed", extra={
                "error": str(exc)[:300]})


def register_thread_handlers(registry: Any, *, manager: Optional[ThreadManager]) -> Any:
    """Register the ``research.thread`` task type.

    When threads are unavailable the type is still registered and fails with a
    clear message, so a caller sees "threads are disabled" rather than "unknown
    task type".
    """
    from jiro.runtime.validation import Field, TaskSchema

    async def handle(ctx: Any) -> Dict[str, Any]:
        if manager is None:
            raise ThreadValidationError(
                "research threads are disabled on this instance")
        return await manager.run(
            ctx.input["thread_id"], owner_key_id=ctx.owner_key_id, ctx=ctx)

    registry.register(
        THREAD_TASK_TYPE,
        handle,
        TaskSchema(THREAD_TASK_TYPE, [
            Field("thread_id", "str", required=True, max_length=64),
        ]),
        description="Run or resume a persistent research thread",
    )
    return registry


__all__ = [
    "THREAD_TASK_TYPE",
    "build_thread_manager",
    "prepare_thread_manager",
    "register_thread_handlers",
    "thread_sweep_loop",
]
