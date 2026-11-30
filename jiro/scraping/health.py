"""Per-engine success tracking and a failure circuit breaker.

Every engine attempt, whether it came from a user search or the scheduled
canary, lands here. Two things read it:

* ``available_engines`` uses it to push an engine that keeps failing to the
  back of the fallback chain, so a blocked engine stops costing a full timeout
  on every request.
* ``/health`` reports the observed success rate per engine. A binary "up" is
  not useful: what an operator needs to know is that Google served 3 of the
  last 50 attempts and the rest were CAPTCHAs.

Deliberately in-process and dependency-free, like the latency recorder. It is
an operational hint, never a correctness input: when nothing has been observed
the tracker says nothing and the fallback chain stays exactly as configured.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Deque, Dict, Iterable, List, Optional

# Engine states reported by snapshot().
STATE_CLOSED = "closed"        # normal, no breaker
STATE_OPEN = "open"            # tripped, deprioritised until the cooldown ends
STATE_UNKNOWN = "unknown"      # no observations yet


class EngineHealth:
    """Rolling outcome window per engine, plus a consecutive-failure breaker.

    Thread-safe: search handlers record from the event loop while a synchronous
    planner or the CLI may read from another thread.
    """

    def __init__(
        self,
        *,
        window: int = 50,
        failure_threshold: int = 5,
        cooldown_seconds: float = 300.0,
    ) -> None:
        self._window = max(5, int(window))
        self._threshold = max(1, int(failure_threshold))
        self._cooldown = max(0.0, float(cooldown_seconds))
        self._lock = threading.Lock()
        self._outcomes: Dict[str, Deque[bool]] = {}
        self._consecutive: Dict[str, int] = {}
        self._open_until: Dict[str, float] = {}
        self._last_ok: Dict[str, float] = {}
        self._last_fail: Dict[str, float] = {}
        self._last_error: Dict[str, str] = {}
        self._last_error_code: Dict[str, str] = {}
        self._ok_total: Dict[str, int] = {}
        self._fail_total: Dict[str, int] = {}

    # -- recording ---------------------------------------------------------

    def record(
        self,
        engine: str,
        ok: bool,
        *,
        error: Optional[str] = None,
        error_code: Optional[str] = None,
        now: Optional[float] = None,
    ) -> None:
        """Record one outcome. ``now`` is monotonic seconds, for tests."""
        ts = time.monotonic() if now is None else now
        with self._lock:
            bucket = self._outcomes.get(engine)
            if bucket is None:
                bucket = self._outcomes[engine] = deque(maxlen=self._window)
            bucket.append(bool(ok))
            if ok:
                self._ok_total[engine] = self._ok_total.get(engine, 0) + 1
                self._consecutive[engine] = 0
                self._last_ok[engine] = ts
                self._open_until.pop(engine, None)
                return

            self._fail_total[engine] = self._fail_total.get(engine, 0) + 1
            n = self._consecutive.get(engine, 0) + 1
            self._consecutive[engine] = n
            self._last_fail[engine] = ts
            if error:
                self._last_error[engine] = error[:300]
            if error_code:
                self._last_error_code[engine] = error_code
            if n >= self._threshold:
                # Every further failure while open extends the cooldown.
                self._open_until[engine] = ts + self._cooldown

    # -- reading -----------------------------------------------------------

    def is_open(self, engine: str, *, now: Optional[float] = None) -> bool:
        """Whether the breaker is currently tripped for ``engine``."""
        ts = time.monotonic() if now is None else now
        with self._lock:
            until = self._open_until.get(engine)
            if until is None:
                return False
            if ts >= until:
                del self._open_until[engine]
                return False
            return True

    def success_rate(self, engine: str) -> Optional[float]:
        with self._lock:
            bucket = self._outcomes.get(engine)
            if not bucket:
                return None
            return sum(1 for ok in bucket if ok) / len(bucket)

    def order(self, engines: Iterable[str]) -> List[str]:
        """Stable reorder: engines with a tripped breaker go last.

        The relative order of healthy engines is preserved, so preference order
        still decides who wins. Engines with no observations count as healthy:
        a new install must not start by demoting everything.
        """
        engines = list(engines)
        healthy = [e for e in engines if not self.is_open(e)]
        open_ = [e for e in engines if self.is_open(e)]
        return healthy + open_

    def state(self, engine: str, *, now: Optional[float] = None) -> Dict[str, Any]:
        """One engine's observable state, suitable for a health payload."""
        ts = time.monotonic() if now is None else now
        with self._lock:
            bucket = self._outcomes.get(engine)
            samples = len(bucket) if bucket else 0
            rate = (
                sum(1 for ok in bucket if ok) / samples if bucket else None
            )
            until = self._open_until.get(engine)
            tripped = until is not None and ts < until
            return {
                "state": (
                    STATE_OPEN if tripped
                    else STATE_CLOSED if samples else STATE_UNKNOWN
                ),
                "success_rate": round(rate, 3) if rate is not None else None,
                "samples": samples,
                "ok": self._ok_total.get(engine, 0),
                "failed": self._fail_total.get(engine, 0),
                "consecutive_failures": self._consecutive.get(engine, 0),
                "last_success_ago_s": (
                    round(ts - self._last_ok[engine], 1)
                    if engine in self._last_ok else None
                ),
                "cooldown_remaining_s": (
                    round(until - ts, 1) if tripped else 0.0
                ),
                "last_error": self._last_error.get(engine),
                "last_error_code": self._last_error_code.get(engine),
            }

    def snapshot(self, engines: Iterable[str]) -> Dict[str, Dict[str, Any]]:
        return {engine: self.state(engine) for engine in engines}

    def reset(self, engine: Optional[str] = None) -> None:
        """Clear observations, for tests and an explicit operator reset."""
        with self._lock:
            if engine is None:
                self._outcomes.clear()
                self._consecutive.clear()
                self._open_until.clear()
                self._last_ok.clear()
                self._last_fail.clear()
                self._last_error.clear()
                self._last_error_code.clear()
                self._ok_total.clear()
                self._fail_total.clear()
                return
            for mapping in (
                self._outcomes, self._consecutive, self._open_until,
                self._last_ok, self._last_fail, self._last_error,
                self._last_error_code, self._ok_total, self._fail_total,
            ):
                mapping.pop(engine, None)


def from_settings(settings: Any) -> EngineHealth:
    """Build a tracker from ``health.circuit_breaker`` config."""
    get = settings.get
    return EngineHealth(
        window=int(get("health.circuit_breaker.window", 50)),
        failure_threshold=int(
            get("health.circuit_breaker.failure_threshold", 5)),
        cooldown_seconds=float(
            get("health.circuit_breaker.cooldown_seconds", 300)),
    )


_default_health: Optional[EngineHealth] = None
_default_lock = threading.Lock()


def default_health() -> EngineHealth:
    """Process-wide tracker shared by the orchestrator and the canary.

    A singleton for the same reason as the latency recorder: the HTTP app and
    the MCP server construct their own orchestrators, and an operator looking
    at /health must see every observation, not only the ones that happened to
    land on the app-level instance.
    """
    global _default_health
    if _default_health is None:
        with _default_lock:
            if _default_health is None:
                _default_health = EngineHealth()
    return _default_health
