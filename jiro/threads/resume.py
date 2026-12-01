"""Restart recovery for research threads.

The durable runtime already recovers the *task* that drives a thread. This
module recovers the *thread*: it finds rows that are not terminal, decides
whether a live process still owns them, and puts the orphaned ones back on the
queue.

Kept as its own module because startup is the one place where a mistake is
expensive: resuming a thread that another worker is still driving duplicates
network calls, and failing to resume one leaves a user waiting forever.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from jiro.log import get_logger
from jiro.threads.manager import ThreadManager

log = get_logger("jiro.threads.resume")


class ThreadResumer:
    """Thin, inspectable wrapper around the manager's recovery pass."""

    def __init__(self, manager: ThreadManager) -> None:
        self._manager = manager

    async def run(self) -> List[str]:
        """Resume every eligible thread. Returns the ids that were restarted."""
        return await self._manager.startup()

    async def report(self) -> Dict[str, Any]:
        """Run recovery and return a machine-readable summary for logs/CLI."""
        resumed = await self.run()
        return {
            "resumed": resumed,
            "count": len(resumed),
            "assume_exclusive": (
                self._manager.config.assume_exclusive_on_start),
        }


async def resume_incomplete(
    manager: Optional[ThreadManager], *, limit: int = 50
) -> List[str]:
    """Convenience wrapper used by the server lifespan and the CLI."""
    if manager is None:
        return []
    return await manager.resume_incomplete(limit=limit)


__all__ = ["ThreadResumer", "resume_incomplete"]
