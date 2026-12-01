"""Tests for live web monitoring (T6).

The suite is hermetic: search and fetch are fakes, the clock is a counter and
alerts are captured in memory. Nothing here touches the network.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest
import pytest_asyncio

from jiro.db import Database
from jiro.mcp import events_extension
from jiro.watch.alerts import AlertDispatcher, parse_alert
from jiro.watch.config import WatchConfig, watch_config
from jiro.watch.diff import (
    canonical_hash,
    diff_text,
    first_difference,
    jaccard,
    normalize_text,
    semantic_similarity,
)
from jiro.watch.errors import (
    WatchConflict,
    WatchNotFound,
    WatchValidationError,
)
from jiro.watch.manager import (
    WatchManager,
    condition_matches,
    parse_duration,
)
from jiro.watch.rules import WatchRepository
from jiro.watch.types import CheckStatus, WatchKind


class FakeWeb:
    """A mutable page plus a scripted search index."""

    def __init__(self) -> None:
        self.page = "<html><body><h1>Pricing</h1><p>Plan A costs $10.</p></body></html>"
        self.status = 200
        self.raise_on_fetch: Optional[BaseException] = None
        self.results: List[Dict[str, Any]] = []
        self.fetches: List[str] = []
        self.searches: List[str] = []

    async def fetch(self, url: str) -> Dict[str, Any]:
        self.fetches.append(url)
        if self.raise_on_fetch is not None:
            raise self.raise_on_fetch
        return {
            "url": url,
            "status": "extracted",
            "text": self.page,
            "http_status": self.status,
        }

    async def search(self, query: str, owner: Optional[str]) -> List[Dict[str, Any]]:
        self.searches.append(query)
        return list(self.results)


class RecordingAlerts(AlertDispatcher):
    def __init__(self) -> None:
        super().__init__(post_json=self._capture)
        self.sent: List[Dict[str, Any]] = []

    async def _capture(self, url: str, payload: Dict[str, Any],
                       timeout: float) -> Dict[str, Any]:
        self.sent.append({"url": url, "payload": payload})
        return {"ok": True, "status": 200}


class Clock:
    def __init__(self, start: float = 1_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def tick(self, seconds: float = 1.0) -> None:
        self.now += seconds


@pytest_asyncio.fixture
async def watch_db(tmp_path: Any) -> Any:
    database = Database(str(tmp_path / "watch.db"))
    await database.connect()
    try:
        yield database
    finally:
        await database.close()


@pytest_asyncio.fixture
async def web() -> FakeWeb:
    return FakeWeb()


@pytest_asyncio.fixture
async def manager(watch_db: Database, web: FakeWeb) -> WatchManager:
    clock = Clock()
    instance = WatchManager(
        watch_db,
        repo=WatchRepository(watch_db, clock=clock),
        config=watch_config(min_interval_seconds=60),
        search=web.search,
        fetch=web.fetch,
        alerts=RecordingAlerts(),
        clock=clock,
    )
    await instance.repo.verify_schema()
    return instance


# ------------------------------------------------------------------ durations


@pytest.mark.parametrize(
    "value,expected",
    [
        ("30s", 30.0),
        ("5m", 300.0),
        ("1h", 3_600.0),
        ("7d", 604_800.0),
        ("2w", 1_209_600.0),
        ("90", 90.0),
        (45, 45.0),
        (1.5, 1.5),
    ],
)
def test_parse_duration(value: Any, expected: float) -> None:
    assert parse_duration(value) == expected


@pytest.mark.parametrize("value", ["", "soon", "5x", 0, -3, "1.2.3h"])
def test_parse_duration_rejects_garbage(value: Any) -> None:
    with pytest.raises(WatchValidationError):
        parse_duration(value)


# -------------------------------------------------------------------- config


def test_config_clamps_values() -> None:
    config = WatchConfig.from_settings({"watch": {
        "tick_seconds": 0, "min_interval_seconds": 5,
        "max_interval_seconds": 10, "max_concurrent_checks": 99,
        "history_days": 0,
    }})
    assert config.tick_seconds == 1.0
    assert config.min_interval_seconds == 5.0
    assert config.max_interval_seconds == 10.0
    assert config.max_concurrent_checks == 8
    assert config.history_days == 1


def test_config_reads_settings_object() -> None:
    settings = SimpleNamespace(raw={"watch": {"enabled": False}})
    assert WatchConfig.from_settings(settings).enabled is False


def test_config_parses_string_booleans() -> None:
    config = WatchConfig.from_settings(
        {"watch": {"enabled": "false", "semantic": "true"}})
    assert config.enabled is False
    assert config.semantic is True


def test_config_rejects_non_mapping() -> None:
    with pytest.raises(WatchValidationError):
        WatchConfig.from_settings({"watch": "nope"})


# --------------------------------------------------------------------- diffs


def test_normalize_strips_markup_and_whitespace() -> None:
    html = "<style>x{}</style><!-- hi --><p>Hello&nbsp; <b>world</b></p>"
    assert normalize_text(html) == "Hello world"


def test_hash_is_stable_across_markup() -> None:
    assert canonical_hash("<p>a b</p>") == canonical_hash(" a  b ")


def test_diff_counts_one_word_change() -> None:
    result = diff_text("Plan A costs $10.", "Plan A costs $12.")
    assert result.changed is True
    assert result.added_words == 1
    assert result.removed_words == 1
    assert "$12" in result.unified


def test_diff_identical_text() -> None:
    result = diff_text("same text", "same text")
    assert result.changed is False
    assert result.unified == ""


def test_first_difference_names_the_change() -> None:
    hint = first_difference("alpha beta gamma", "alpha delta gamma")
    assert "delta" in hint


def test_jaccard_bounds() -> None:
    assert jaccard("a b c", "a b c") == 1.0
    assert jaccard("a b", "c d") == 0.0


def test_semantic_similarity_falls_back_without_embedder() -> None:
    score, used = semantic_similarity("the cat sat", "the cat sat down")
    assert 0.0 < score < 1.0
    assert used is False


# ----------------------------------------------------------------- conditions


@pytest.mark.parametrize(
    "condition,text,expected",
    [
        ("changed", "anything", True),
        ("contains:beta", "alpha beta", True),
        ("contains:BETA", "alpha beta", True),
        ("contains:zulu", "alpha beta", False),
        ("not_contains:zulu", "alpha beta", True),
        ("not_contains:beta", "alpha beta", False),
    ],
)
def test_condition_matches(condition: str, text: str, expected: bool) -> None:
    assert condition_matches(condition, text) is expected


# --------------------------------------------------------------------- alerts


def test_parse_alert_variants() -> None:
    assert parse_alert("mcp").kind == "mcp"
    assert parse_alert(None).kind == "mcp"
    assert parse_alert("none").kind == "none"
    assert parse_alert("log").kind == "log"
    assert parse_alert("webhook:https://example.test/h").target == (
        "https://example.test/h")
    assert parse_alert("webhook=https://example.test/h").target == (
        "https://example.test/h")
    assert parse_alert("https://example.test/h").kind == "webhook"


def test_parse_alert_rejects_unknown() -> None:
    with pytest.raises(WatchValidationError):
        parse_alert("email:me@example.test")


# ---------------------------------------------------------------------- rules


async def test_url_rule_requires_http(manager: WatchManager) -> None:
    with pytest.raises(WatchValidationError):
        await manager.create(WatchKind.URL, "example.com",
                             owner_key_id="k1")


async def test_social_rule_requires_platform(manager: WatchManager) -> None:
    with pytest.raises(WatchValidationError):
        await manager.create(WatchKind.SOCIAL, "jiro",
                             owner_key_id="k1")


async def test_unknown_kind_rejected(manager: WatchManager) -> None:
    with pytest.raises(WatchValidationError):
        await manager.create("rss", "https://example.test/feed",
                             owner_key_id="k1")


async def test_interval_is_clamped_to_config(manager: WatchManager) -> None:
    rule = await manager.create(
        WatchKind.TOPIC, "pricing", owner_key_id="k1", interval_seconds="1s")
    assert rule.interval_seconds == 60.0


async def test_rule_limit(manager: WatchManager) -> None:
    manager._config = watch_config(max_rules=1)
    await manager.create(WatchKind.TOPIC, "one", owner_key_id="k1")
    with pytest.raises(WatchConflict):
        await manager.create(WatchKind.TOPIC, "two", owner_key_id="k1")


async def test_owner_scoping(manager: WatchManager) -> None:
    rule = await manager.create(WatchKind.TOPIC, "mine", owner_key_id="k1")
    assert await manager.list(owner_key_id="k2") == []
    with pytest.raises(WatchNotFound):
        await manager.get(rule.id, owner_key_id="k2")
    with pytest.raises(WatchNotFound):
        await manager.remove(rule.id, owner_key_id="k2")


async def test_pause_and_resume(manager: WatchManager) -> None:
    rule = await manager.create(WatchKind.TOPIC, "pricing",
                                owner_key_id="k1")
    paused = await manager.pause(rule.id, owner_key_id="k1")
    assert paused.enabled is False
    assert paused.next_check_at is None
    with pytest.raises(WatchConflict):
        await manager.check(rule.id, owner_key_id="k1")
    resumed = await manager.resume(rule.id, owner_key_id="k1")
    assert resumed.enabled is True
    assert resumed.next_check_at is not None


async def test_build_watch_manager_honours_enabled(
    watch_db: Database,
) -> None:
    from jiro.watch.app import build_watch_manager

    assert build_watch_manager(
        None, watch_db, config=watch_config(enabled=False)) is None


async def test_build_watch_manager_disables_on_bad_config(
    watch_db: Database,
) -> None:
    from jiro.watch.app import build_watch_manager

    assert build_watch_manager({"watch": "not-a-mapping"}, watch_db) is None



# --------------------------------------------------------------------- checks


async def test_baseline_then_unchanged_then_changed(
    manager: WatchManager, web: FakeWeb
) -> None:
    rule = await manager.create(
        WatchKind.URL, "https://example.test/pricing", owner_key_id="k1")

    baseline = await manager.check(rule.id, owner_key_id="k1")
    assert baseline.status is CheckStatus.BASELINE
    assert baseline.changed is False

    unchanged = await manager.check(rule.id, owner_key_id="k1")
    assert unchanged.status is CheckStatus.UNCHANGED
    assert unchanged.summary == "no change"

    web.page = web.page.replace("$10", "$12")
    changed = await manager.check(rule.id, owner_key_id="k1")
    assert changed.status is CheckStatus.CHANGED
    assert changed.changed is True
    assert changed.condition_matched is True
    assert changed.added_words == 1
    assert changed.removed_words == 1
    assert "$12" in changed.diff or "12" in changed.diff

    events = await manager.events_since(owner_key_id="k1")
    assert [event["type"] for event in events] == ["watch.changed"]
    assert events[0]["ruleId"] == rule.id
    assert events[0]["metadata"]["check_id"] == changed.id
    assert float(events[0]["cursor"]) == pytest.approx(changed.checked_at)

    sent = manager._alerts.sent
    assert sent == []  # default alert is the MCP event stream


async def test_error_keeps_last_good_baseline(
    manager: WatchManager, web: FakeWeb
) -> None:
    rule = await manager.create(
        WatchKind.URL, "https://example.test/pricing", owner_key_id="k1")
    await manager.check(rule.id, owner_key_id="k1")

    web.raise_on_fetch = RuntimeError("boom")
    failed = await manager.check(rule.id, owner_key_id="k1")
    assert failed.status is CheckStatus.ERROR
    assert "RuntimeError" in (failed.error or "")

    stored = await manager.get(rule.id, owner_key_id="k1")
    assert stored.last_hash != ""
    assert "Plan A" in stored.last_snapshot

    events = await manager.events_since(owner_key_id="k1")
    assert [event["type"] for event in events] == ["watch.error"]


async def test_condition_that_does_not_match_suppresses_alert(
    manager: WatchManager, web: FakeWeb
) -> None:
    rule = await manager.create(
        WatchKind.URL, "https://example.test/pricing", owner_key_id="k1",
        condition="contains:enterprise")
    await manager.check(rule.id, owner_key_id="k1")
    web.page = web.page.replace("$10", "$12")

    result = await manager.check(rule.id, owner_key_id="k1")
    assert result.status is CheckStatus.UNCHANGED
    assert result.changed is True
    assert result.condition_matched is False
    assert await manager.events_since(owner_key_id="k1") == []


async def test_semantic_mode_stores_similarity(
    manager: WatchManager, web: FakeWeb
) -> None:
    manager._config = watch_config(min_interval_seconds=60, semantic=True)
    rule = await manager.create(
        WatchKind.URL, "https://example.test/pricing", owner_key_id="k1",
        diff_mode="semantic")
    await manager.check(rule.id, owner_key_id="k1")
    web.page = web.page.replace("$10", "$12")
    changed = await manager.check(rule.id, owner_key_id="k1")
    assert changed.semantic_similarity is not None
    assert 0.0 <= changed.semantic_similarity <= 1.0


async def test_topic_rule_uses_search(manager: WatchManager, web: FakeWeb) -> None:
    web.results = [
        {"title": "OpenAI pricing", "link": "https://openai.test/pricing",
         "snippet": "New tiers"},
    ]
    rule = await manager.create(
        WatchKind.TOPIC, "OpenAI pricing", owner_key_id="k1")
    await manager.check(rule.id, owner_key_id="k1")
    assert web.searches == ["OpenAI pricing"]
    web.results = web.results + [
        {"title": "OpenAI pricing update", "link": "https://openai.test/x",
         "snippet": "Another change"},
    ]
    changed = await manager.check(rule.id, owner_key_id="k1")
    assert changed.status is CheckStatus.CHANGED


async def test_social_rule_scopes_search_to_platform(
    manager: WatchManager, web: FakeWeb
) -> None:
    rule = await manager.create(
        WatchKind.SOCIAL, "jirosearch", owner_key_id="k1",
        platform="reddit")
    await manager.check(rule.id, owner_key_id="k1")
    assert web.searches == ["jirosearch site:reddit.com"]


async def test_webhook_alert_is_dispatched(
    watch_db: Database, web: FakeWeb
) -> None:
    alerts = RecordingAlerts()
    clock = Clock()
    manager = WatchManager(
        watch_db,
        repo=WatchRepository(watch_db, clock=clock),
        config=watch_config(min_interval_seconds=60),
        search=web.search, fetch=web.fetch, alerts=alerts, clock=clock,
    )
    rule = await manager.create(
        WatchKind.URL, "https://example.test/pricing", owner_key_id="k1",
        alert="webhook:https://hooks.test/watch")
    await manager.check(rule.id, owner_key_id="k1")
    web.page = web.page.replace("$10", "$12")
    await manager.check(rule.id, owner_key_id="k1")
    assert len(alerts.sent) == 1
    assert alerts.sent[0]["url"] == "https://hooks.test/watch"
    assert alerts.sent[0]["payload"]["type"] == "watch.changed"


# ---------------------------------------------------------------- scheduler


async def test_run_due_claims_and_advances(manager: WatchManager) -> None:
    rule = await manager.create(
        WatchKind.URL, "https://example.test/pricing", owner_key_id="k1",
        interval_seconds="1h")
    results = await manager.run_due()
    assert len(results) == 1
    assert results[0].status is CheckStatus.BASELINE

    stored = await manager.get(rule.id, owner_key_id="k1")
    assert stored.next_check_at == pytest.approx(stored.last_checked_at + 3_600)

    assert await manager.run_due() == []


async def test_claim_is_atomic(manager: WatchManager) -> None:
    rule = await manager.create(
        WatchKind.TOPIC, "pricing", owner_key_id="k1")
    now = manager._clock()
    assert await manager.repo.claim(
        rule.id, now=now, next_check_at=now + 10) is True
    assert await manager.repo.claim(
        rule.id, now=now, next_check_at=now + 10) is False


async def test_prune_history_drops_old_rows(manager: WatchManager) -> None:
    rule = await manager.create(
        WatchKind.TOPIC, "pricing", owner_key_id="k1")
    await manager.check(rule.id, owner_key_id="k1")
    manager._clock.now += 31 * 86_400
    removed = await manager.prune_history()
    assert removed == 1
    assert await manager.history(rule.id, owner_key_id="k1") == []


# ------------------------------------------------------------------- events


async def test_events_cursor_is_exclusive(manager: WatchManager, web: FakeWeb) -> None:
    rule = await manager.create(
        WatchKind.URL, "https://example.test/pricing", owner_key_id="k1")
    await manager.check(rule.id, owner_key_id="k1")
    web.page = web.page.replace("$10", "$12")
    changed = await manager.check(rule.id, owner_key_id="k1")

    later = await manager.events_since(
        owner_key_id="k1", after=changed.checked_at)
    assert later == []
    earlier = await manager.events_since(owner_key_id="k1", after=0)
    assert len(earlier) == 1


async def test_watch_events_merge_into_mcp_stream(
    manager: WatchManager, web: FakeWeb
) -> None:
    async def no_tasks(*, owner_key_id: Optional[str], limit: int) -> List[Any]:
        return []

    server = SimpleNamespace(
        runtime=SimpleNamespace(list=no_tasks),
        task_owner="k1",
        watch=manager,
    )
    rule = await manager.create(
        WatchKind.URL, "https://example.test/pricing", owner_key_id="k1")
    await manager.check(rule.id, owner_key_id="k1")
    web.page = web.page.replace("$10", "$12")
    await manager.check(rule.id, owner_key_id="k1")

    payload = await events_extension.handle(server, "events/poll", {})
    events = payload["events"]
    assert [event["type"] for event in events] == ["watch.changed"]
    assert events[0]["taskId"] is None
    assert events[0]["metadata"]["rule_id"] == rule.id

    listing = await events_extension.handle(server, "events/list", {})
    assert "watch.changed" in listing["eventTypes"]
    assert listing["watchEventTypes"] == ["watch.changed", "watch.error"]


async def test_watch_events_hidden_from_other_owner(
    manager: WatchManager, web: FakeWeb
) -> None:
    async def no_tasks(*, owner_key_id: Optional[str], limit: int) -> List[Any]:
        return []

    server = SimpleNamespace(
        runtime=SimpleNamespace(list=no_tasks),
        task_owner="someone-else",
        watch=manager,
    )
    rule = await manager.create(
        WatchKind.URL, "https://example.test/pricing", owner_key_id="k1")
    await manager.check(rule.id, owner_key_id="k1")
    web.page = web.page.replace("$10", "$12")
    await manager.check(rule.id, owner_key_id="k1")

    payload = await events_extension.handle(server, "events/poll", {})
    assert payload["events"] == []


async def test_task_filter_excludes_watch_events(
    manager: WatchManager, web: FakeWeb
) -> None:
    async def get_task(task_id: str, *, owner_key_id: Optional[str]) -> Any:
        return SimpleNamespace(id=task_id)

    async def no_events(task_id: str, *, owner_key_id: Optional[str],
                        limit: int) -> List[Any]:
        return []

    server = SimpleNamespace(
        runtime=SimpleNamespace(get=get_task, events=no_events),
        task_owner="k1",
        watch=manager,
    )
    rule = await manager.create(
        WatchKind.URL, "https://example.test/pricing", owner_key_id="k1")
    await manager.check(rule.id, owner_key_id="k1")
    web.page = web.page.replace("$10", "$12")
    await manager.check(rule.id, owner_key_id="k1")

    payload = await events_extension.handle(
        server, "events/poll", {"taskId": "tsk_1"})
    assert payload["events"] == []


# ------------------------------------------------------------------ removal


async def test_remove_deletes_history_and_events(
    manager: WatchManager, web: FakeWeb
) -> None:
    rule = await manager.create(
        WatchKind.URL, "https://example.test/pricing", owner_key_id="k1")
    await manager.check(rule.id, owner_key_id="k1")
    web.page = web.page.replace("$10", "$12")
    await manager.check(rule.id, owner_key_id="k1")
    assert await manager.remove(rule.id, owner_key_id="k1") is True
    assert await manager.list(owner_key_id="k1") == []
    assert await manager.events_since(owner_key_id="k1") == []
    with pytest.raises(WatchNotFound):
        await manager.remove(rule.id, owner_key_id="k1")
