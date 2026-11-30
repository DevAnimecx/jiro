"""Scheduled engine canary.

A search API is only as good as the engines behind it, and engines fail in
ways that do not raise: Google starts answering 200 with a CAPTCHA page,
Yandex changes a class name and returns zero rows, a proxy pool gets drained.
None of that shows up until a user runs a query and gets a substituted answer.

The canary issues one real query per configured engine on an interval and feeds
the outcome into the shared :class:`~jiro.scraping.health.EngineHealth` tracker.
The request path already records real traffic there; the canary is what keeps
the picture fresh on an idle instance, and what catches a break before the next
user does.

Runs in-process. There is no external scheduler, no metrics backend and no
account: it starts with the server and stops with it.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional

from jiro.log import get_logger
from jiro.scraping.health import EngineHealth

log = get_logger("jiro.canary")


class EngineCanary:
    """Periodic live probe of every configured engine."""

    def __init__(self, orchestrator: Any, settings: Any,
                 health: Optional[EngineHealth] = None) -> None:
        self.orchestrator = orchestrator
        self.settings = settings
        self.health = health or getattr(orchestrator, "health", None)
        get = settings.get
        self.enabled = bool(get("health.canary.enabled", True))
        self.interval = max(60.0, float(get("health.canary.interval_seconds", 900)))
        self.timeout = max(5.0, float(get("health.canary.timeout_seconds", 15)))
        self.initial_delay = max(
            0.0, float(get("health.canary.initial_delay_seconds", 60)))
        self.query = str(get("health.canary.query", "jiro"))
        self._task: Optional[asyncio.Task] = None
        self._runs = 0
        self._last_run: Optional[float] = None
        self._last_duration_ms: Optional[float] = None
        self._last: Dict[str, Any] = {}

    # -- one pass ----------------------------------------------------------

    async def run_once(self) -> Dict[str, Any]:
        """Probe every configured engine once and record the outcomes."""
        names: List[str]
        try:
            names = list(self.settings.engines) or list(self.orchestrator.registry.names())
        except Exception:
            names = list(self.orchestrator.registry.names())

        before = {
            name: self.health.is_open(name) if self.health else False
            for name in names
        }
        started = time.perf_counter()
        probes = await asyncio.gather(
            *[self._probe(name) for name in names],
            return_exceptions=True,
        )
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)

        results: Dict[str, Any] = {}
        for name, probe in zip(names, probes):
            if isinstance(probe, BaseException):
                results[name] = {"ok": False, "error": str(probe),
                                 "error_code": type(probe).__name__}
            else:
                results[name] = probe

        if self.health is not None:
            for name in names:
                now_open = self.health.is_open(name)
                if now_open and not before.get(name):
                    log.warning("engine canary tripped the breaker",
                                extra={"engine": name,
                                       "error": results[name].get("error"),
                                       "error_code": results[name].get("error_code"),
                                       "cooldown_s": self.health.state(name)[
                                           "cooldown_remaining_s"]})
                elif before.get(name) and not now_open:
                    log.info("engine recovered", extra={"engine": name})

        healthy = sum(1 for r in results.values() if r.get("ok"))
        self._runs += 1
        self._last_run = time.time()
        self._last_duration_ms = elapsed_ms
        self._last = {
            "ran_at": self._last_run,
            "duration_ms": elapsed_ms,
            "healthy": healthy,
            "total": len(names),
            "engines": results,
        }
        if healthy == len(names):
            log.info("engine canary finished",
                     extra={"healthy": healthy, "total": len(names),
                            "duration_ms": elapsed_ms})
        else:
            log.warning("engine canary found unhealthy engines",
                        extra={"healthy": healthy, "total": len(names),
                               "duration_ms": elapsed_ms})
        return self._last

    async def _probe(self, name: str) -> Dict[str, Any]:
        try:
            return await self.orchestrator.probe_engine(
                name, timeout=self.timeout, query=self.query)
        except Exception as exc:  # probe_engine is meant to swallow, belt and braces
            return {"ok": False, "reachable": False, "error": str(exc),
                    "error_code": type(exc).__name__}

    # -- scheduling --------------------------------------------------------

    def start(self) -> None:
        if not self.enabled or self._task is not None:
            return
        self._task = asyncio.create_task(self._loop(), name="jiro-engine-canary")
        log.info("engine canary scheduled",
                 extra={"interval_s": self.interval,
                        "initial_delay_s": self.initial_delay})

    async def _loop(self) -> None:
        try:
            await asyncio.sleep(self.initial_delay)
            while True:
                try:
                    await self.run_once()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # a canary must never kill the loop
                    log.warning("engine canary run failed",
                                extra={"error": str(exc)})
                await asyncio.sleep(self.interval)
        except asyncio.CancelledError:
            pass

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:
            pass

    def status(self) -> Dict[str, Any]:
        """Scheduler state, merged into ``/health``."""
        return {
            "enabled": self.enabled,
            "interval_s": self.interval,
            "runs": self._runs,
            "last_run": self._last_run,
            "last_duration_ms": self._last_duration_ms,
            "last_healthy": self._last.get("healthy"),
            "last_total": self._last.get("total"),
        }
