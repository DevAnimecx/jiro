"""Per-engine success tracking, the fallback breaker and the canary.

These cover the operational side of the engine layer, not the parsers:

* a window of outcomes becomes a success rate an operator can act on;
* repeated failures demote an engine without ever removing it;
* an explicit engine request keeps its place at the head;
* the canary records real probe outcomes into the same tracker the request
  path uses, so /health is fresh on an idle instance.
"""

from __future__ import annotations

import pytest

from jiro.scraping.canary import EngineCanary
from jiro.scraping.health import (
    STATE_CLOSED,
    STATE_OPEN,
    STATE_UNKNOWN,
    EngineHealth,
    default_health,
)


# ---------------------------------------------------------------------------
# tracker
# ---------------------------------------------------------------------------
def test_no_observations_is_unknown_not_healthy():
    health = EngineHealth()
    state = health.state("google")
    assert state["state"] == STATE_UNKNOWN
    assert state["success_rate"] is None
    assert state["samples"] == 0


def test_success_rate_and_totals():
    health = EngineHealth(window=10)
    for ok in (True, True, False, True):
        health.record("google", ok)
    state = health.state("google")
    assert state["state"] == STATE_CLOSED
    assert state["samples"] == 4
    assert state["ok"] == 3
    assert state["failed"] == 1
    assert state["success_rate"] == 0.75


def test_window_is_bounded():
    health = EngineHealth(window=5)
    for _ in range(20):
        health.record("bing", True)
    assert health.state("bing")["samples"] == 5


def test_breaker_opens_at_threshold():
    health = EngineHealth(failure_threshold=3, cooldown_seconds=60)
    for _ in range(2):
        health.record("yandex", False, error="bot wall",
                      error_code="engine_blocked", now=100.0)
    assert health.is_open("yandex", now=100.0) is False
    health.record("yandex", False, error="bot wall",
                  error_code="engine_blocked", now=100.0)
    assert health.is_open("yandex", now=100.0) is True
    assert health.state("yandex", now=100.0)["state"] == STATE_OPEN
    assert health.state("yandex", now=100.0)["last_error_code"] == "engine_blocked"


def test_breaker_cooldown_expires():
    health = EngineHealth(failure_threshold=2, cooldown_seconds=30)
    health.record("baidu", False, now=0.0)
    health.record("baidu", False, now=0.0)
    assert health.is_open("baidu", now=10.0) is True
    assert health.is_open("baidu", now=31.0) is False
    assert health.state("baidu", now=31.0)["state"] == STATE_CLOSED


def test_success_closes_the_breaker_immediately():
    health = EngineHealth(failure_threshold=2, cooldown_seconds=10_000)
    health.record("brave", False, now=0.0)
    health.record("brave", False, now=0.0)
    assert health.is_open("brave", now=1.0)
    health.record("brave", True, now=2.0)
    assert health.is_open("brave", now=2.0) is False
    assert health.state("brave")["consecutive_failures"] == 0


def test_order_demotes_open_engines_and_keeps_relative_order():
    health = EngineHealth(failure_threshold=1, cooldown_seconds=600)
    health.record("bing", False)
    assert health.order(["google", "bing", "brave"]) == ["google", "brave", "bing"]


def test_order_leaves_unobserved_engines_alone():
    health = EngineHealth()
    assert health.order(["google", "bing"]) == ["google", "bing"]


def test_reset_clears_one_engine_or_all():
    health = EngineHealth(failure_threshold=1)
    health.record("a", False)
    health.record("b", False)
    health.reset("a")
    assert health.state("a")["samples"] == 0
    assert health.state("b")["samples"] == 1
    health.reset()
    assert health.state("b")["samples"] == 0


# ---------------------------------------------------------------------------
# orchestrator integration (no network)
# ---------------------------------------------------------------------------
@pytest.fixture
def orch(settings):
    from jiro.cache import CacheManager
    from jiro.scraping.engines import SearchOrchestrator

    scraping = settings.raw["scraping"]
    scraping["engines"] = ["google", "bing", "brave"]
    scraping["fallback_order"] = ["google", "bing", "brave"]
    return SearchOrchestrator(
        settings, None, CacheManager(None, memory=True, ttl=60))


def test_available_engines_demotes_a_tripped_engine(orch):
    for _ in range(5):
        orch.health.record("google", False, error_code="engine_blocked")
    assert orch.available_engines("auto") == ["bing", "brave", "google"]


def test_explicit_request_keeps_its_head_even_when_tripped(orch):
    for _ in range(5):
        orch.health.record("google", False, error_code="engine_blocked")
    # The caller asked for google by name; it must still be attempted first.
    assert orch.available_engines("google")[0] == "google"


def test_engines_info_reports_health(orch):
    import asyncio

    orch.health.record("bing", True)
    info = asyncio.run(orch.engines_info())
    by_name = {e["name"]: e for e in info}
    assert by_name["bing"]["health"]["success_rate"] == 1.0
    assert "health" in by_name["google"]


# ---------------------------------------------------------------------------
# canary
# ---------------------------------------------------------------------------
class _FakeOrchestrator:
    def __init__(self, outcomes):
        self.outcomes = outcomes
        self.probed = []
        self.health = default_health()

    async def probe_engine(self, name, *, timeout, query):
        self.probed.append((name, timeout, query))
        outcome = self.outcomes[name]
        # Mirror the real probe_engine: recording belongs to the probe, so the
        # canary and the request path can never disagree about an outcome.
        self.health.record(name, bool(outcome.get("ok")),
                           error=outcome.get("error"),
                           error_code=outcome.get("error_code"))
        return outcome


@pytest.mark.asyncio
async def test_canary_records_probe_outcomes(settings):
    settings.raw["scraping"]["engines"] = ["google", "bing"]
    orch = _FakeOrchestrator({
        "google": {"ok": True, "results": 1},
        "bing": {"ok": False, "error": "blocked", "error_code": "engine_blocked"},
    })
    canary = EngineCanary(orch, settings, health=orch.health)

    await canary.run_once()

    assert {p[0] for p in orch.probed} == {"google", "bing"}
    assert orch.health.state("google")["samples"] == 1
    assert orch.health.state("google")["success_rate"] == 1.0
    assert orch.health.state("bing")["success_rate"] == 0.0
    status = canary.status()
    assert status["runs"] == 1
    assert status["last_healthy"] == 1
    assert status["last_total"] == 2


@pytest.mark.asyncio
async def test_canary_survives_a_probe_that_raises(settings):
    settings.raw["scraping"]["engines"] = ["google"]

    class _Raising(_FakeOrchestrator):
        async def probe_engine(self, name, *, timeout, query):
            raise RuntimeError("unexpected")

    orch = _Raising({})
    canary = EngineCanary(orch, settings, health=orch.health)
    result = await canary.run_once()
    assert result["engines"]["google"]["ok"] is False
    assert result["engines"]["google"]["error_code"] == "RuntimeError"


@pytest.mark.asyncio
async def test_canary_disabled_does_not_start(settings):
    settings.raw.setdefault("health", {}).setdefault("canary", {})["enabled"] = False
    orch = _FakeOrchestrator({"google": {"ok": True}})
    canary = EngineCanary(orch, settings, health=orch.health)
    canary.start()
    assert canary._task is None
    assert canary.status()["enabled"] is False
    await canary.stop()


@pytest.mark.asyncio
async def test_canary_start_and_stop(settings):
    settings.raw["scraping"]["engines"] = ["google"]
    settings.raw.setdefault("health", {}).setdefault("canary", {})[
        "initial_delay_seconds"] = 3600
    orch = _FakeOrchestrator({"google": {"ok": True}})
    canary = EngineCanary(orch, settings, health=orch.health)
    canary.start()
    assert canary._task is not None
    await canary.stop()
    assert canary._task is None
