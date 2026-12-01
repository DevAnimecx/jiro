"""Composition helpers for live web monitoring.

Keeps the server, CLI and MCP layers free of construction details. A bad watch
config disables the feature; it never stops search from serving.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

from jiro.db import Database
from jiro.log import get_logger
from jiro.watch.alerts import AlertDispatcher
from jiro.watch.config import WatchConfig
from jiro.watch.manager import FetchFn, SearchFn, WatchManager
from jiro.watch.rules import WatchRepository

log = get_logger("jiro.watch.app")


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


def build_watch_manager(
    settings: Any,
    db: Database,
    *,
    orchestrator: Any = None,
    client: Any = None,
    config: Optional[WatchConfig] = None,
    search: Optional[SearchFn] = None,
    fetch: Optional[FetchFn] = None,
    alerts: Optional[AlertDispatcher] = None,
) -> Optional[WatchManager]:
    """Build a manager, or return ``None`` when watch is disabled."""
    try:
        resolved = config or WatchConfig.from_settings(settings)
    except Exception as exc:
        log.error("invalid watch config; watch disabled", extra={
            "error": str(exc)[:300]})
        return None
    if not resolved.enabled:
        log.info("watch disabled by configuration")
        return None

    repo = WatchRepository(db)
    resolved_search = search or (
        _search_adapter(orchestrator) if orchestrator is not None else None)
    resolved_fetch = fetch
    if resolved_fetch is None and client is not None:
        try:
            from jiro.research.config import ResearchConfig
            from jiro.research.fetch import SourceFetcher

            resolved_fetch = _fetch_adapter(SourceFetcher(
                ResearchConfig.from_settings(settings), client))
        except Exception as exc:
            log.warning("watch fetcher unavailable; URL checks will fail",
                        extra={"error": str(exc)[:300]})
    return WatchManager(
        db, repo=repo, config=resolved, search=resolved_search,
        fetch=resolved_fetch, alerts=alerts,
    )


async def prepare_watch_manager(manager: Optional[WatchManager]) -> None:
    """Verify the schema once. Raises so the caller can disable the feature."""
    if manager is None:
        return
    try:
        await manager.repo.verify_schema()
    except Exception as exc:
        log.error("watch schema is incomplete; watch disabled", extra={
            "error": str(exc)[:300]})
        raise


async def watch_scheduler_loop(
    manager: WatchManager, *, interval: float
) -> None:
    """Check due rules forever. ``interval <= 0`` disables the loop."""
    if interval <= 0:
        return
    while True:
        try:
            await manager.run_due()
            await manager.prune_history()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            log.warning("watch scheduler tick failed", extra={
                "error": str(exc)[:300]})
        await asyncio.sleep(interval)


__all__ = [
    "build_watch_manager",
    "prepare_watch_manager",
    "watch_scheduler_loop",
]
