"""T5 "Nexus" research-thread tests.

The thread machine is exercised end to end against a real SQLite file and the
real durable runtime. Only the two network adapters (search and fetch) are
scripted, because tests must never reach the web.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest
import pytest_asyncio
from typer.testing import CliRunner

from jiro.db import Database
from jiro.mcp import tasks_extension
from jiro.runtime import HandlerRegistry
from jiro.runtime.errors import TaskNotFound
from jiro.threads.app import (
    build_thread_manager,
    prepare_thread_manager,
    register_thread_handlers,
)
from jiro.threads.config import ThreadConfig, thread_config
from jiro.threads.errors import (
    ThreadConflict,
    ThreadNotFound,
    ThreadValidationError,
)
from jiro.threads.manager import ThreadManager
from jiro.threads.state import ThreadRepository
from jiro.threads.steer import (
    normalise_instruction,
    parse_action,
    parse_instruction,
)
from jiro.threads.types import (
    NodeKind,
    NodeStatus,
    SteeringAction,
    ThreadState,
)

from tests.conftest_runtime import (  # noqa: F401  (fixture re-export)
    make_runtime,
    runtime_settings,
)


# --------------------------------------------------------------------- fakes


class FakeWeb:
    """Deterministic search + fetch doubles with controllable gates."""

    def __init__(self) -> None:
        self.search_calls: List[str] = []
        self.fetch_calls: List[str] = []
        self.gate: Optional[asyncio.Event] = None
        self.fetch_gate: Optional[asyncio.Event] = None
        self.fetch_started = asyncio.Event()
        self.search_started = asyncio.Event()
        self.delay = 0.0
        self.fail_search = False

    async def search(self, query: str, owner: Optional[str]) -> List[Dict[str, Any]]:
        self.search_calls.append(query)
        self.search_started.set()
        if self.gate is not None:
            await self.gate.wait()
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail_search:
            raise RuntimeError("search backend unavailable")
        slug = "".join(ch if ch.isalnum() else "-" for ch in query.lower())[:40]
        return [
            {
                "title": f"{query} overview",
                "link": f"https://{slug}.example.com/a",
                "snippet": f"Snippet about {query}",
                "engine": "fake",
                "position": 1,
            },
            {
                "title": f"{query} analysis",
                "link": f"https://{slug}.example.org/b",
                "snippet": f"Analysis of {query}",
                "engine": "fake",
                "position": 2,
            },
        ]

    async def fetch(self, url: str) -> Dict[str, Any]:
        self.fetch_calls.append(url)
        self.fetch_started.set()
        if self.fetch_gate is not None:
            await self.fetch_gate.wait()
        if self.delay:
            await asyncio.sleep(self.delay)
        slug = url.split("//", 1)[-1].split(".", 1)[0]
        return {
            "status": "extracted",
            "final_url": url,
            "title": f"Page for {slug}",
            "domain": url.split("//", 1)[-1].split("/", 1)[0],
            "text": f"Body text about {slug}. " * 40,
            "char_count": len(f"Body text about {slug}. " * 40),
        }


def make_manager(
    db: Database, web: FakeWeb, **overrides: Any
) -> ThreadManager:
    defaults: Dict[str, Any] = {
        "max_concurrent_queries": 2,
        "max_concurrent_fetches": 2,
        "max_sources": 6,
        "stage_timeout_seconds": 10.0,
        "lease_ttl_seconds": 60.0,
    }
    defaults.update(overrides)
    return ThreadManager(
        db,
        config=thread_config(**defaults),
        search=web.search,
        fetch=web.fetch,
    )


async def wait_until(predicate: Any, *, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if await predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition was not met before the timeout")


# ------------------------------------------------------------------ fixtures


@pytest_asyncio.fixture
async def thread_db(tmp_path: Any) -> Any:
    database = Database(str(tmp_path / "threads.db"))
    await database.connect()
    try:
        yield database
    finally:
        await database.close()


@pytest_asyncio.fixture
async def web() -> FakeWeb:
    return FakeWeb()


@pytest_asyncio.fixture
async def manager(thread_db: Database, web: FakeWeb) -> ThreadManager:
    instance = make_manager(thread_db, web)
    await instance.repo.verify_schema()
    return instance


# ---------------------------------------------------------------- the machine


async def test_spawn_poll_steer_complete(
    manager: ThreadManager, web: FakeWeb
) -> None:
    """Spawn, observe progress, add a query mid-flight, then complete."""
    web.gate = asyncio.Event()
    record = await manager.create(
        "Research top 5 competitors", start=False)
    assert record.state is ThreadState.QUEUED

    running = asyncio.create_task(
        manager.run(record.id, owner_key_id=None))
    await asyncio.wait_for(web.search_started.wait(), timeout=5)

    status = await manager.status(record.id, owner_key_id=None)
    assert status["state"] in ("planning", "executing")
    assert status["progress"]["nodes_total"] >= 1

    steered = await manager.steer(
        record.id, "add query: pricing in India", owner_key_id=None)
    assert steered["accepted"] is True
    assert steered["action"] == "add_query"

    web.gate.set()
    result = await asyncio.wait_for(running, timeout=10)

    assert result["state"] == "completed"
    assert result["answer"]
    assert result["citations"]

    nodes = await manager.repo.list_nodes(record.id, owner_key_id=None)
    queries = [node.text for node in nodes if node.kind is NodeKind.QUERY]
    assert "pricing in India" in queries
    assert all(node.status is not NodeStatus.PENDING for node in nodes)

    steering = await manager.repo.list_steering(record.id, owner_key_id=None)
    assert steering and steering[0].applied is True


async def test_narrow_steer_rewrites_pending_queries(
    thread_db: Database, web: FakeWeb
) -> None:
    # One worker at a time leaves the second planned query pending, which is
    # exactly what a "narrow" instruction is supposed to rewrite.
    manager = make_manager(thread_db, web, max_concurrent_queries=1)
    await manager.repo.verify_schema()
    web.gate = asyncio.Event()
    record = await manager.create("Research top 5 competitors", start=False)
    running = asyncio.create_task(manager.run(record.id, owner_key_id=None))
    await asyncio.wait_for(web.search_started.wait(), timeout=5)

    payload = await manager.steer(
        record.id, "narrow to India only", owner_key_id=None)
    assert payload["action"] == "narrow"
    web.gate.set()
    result = await asyncio.wait_for(running, timeout=10)

    assert result["state"] == "completed"
    nodes = await manager.repo.list_nodes(
        record.id, owner_key_id=None, kind=NodeKind.QUERY)
    assert any("India" in node.text for node in nodes)
    assert any(
        node.payload.get("narrowed_by") == "India" for node in nodes)


async def test_kill_at_half_resumes_after_restart(
    thread_db: Database, web: FakeWeb
) -> None:
    """Pause while fetching, rebuild the manager, resume without re-searching."""
    first = make_manager(thread_db, web, max_concurrent_fetches=1)
    await first.repo.verify_schema()
    web.fetch_gate = asyncio.Event()

    record = await first.create("Research churn drivers", start=False)
    running = asyncio.create_task(first.run(record.id, owner_key_id=None))
    await asyncio.wait_for(web.fetch_started.wait(), timeout=5)

    # 50%: every query finished, the first fetch is in flight.
    await first.pause(record.id, owner_key_id=None)
    web.fetch_gate.set()
    paused = await asyncio.wait_for(running, timeout=10)
    assert paused["state"] == "paused"

    searches_before = len(web.search_calls)
    queries_before = await first.repo.list_nodes(
        record.id, owner_key_id=None, kind=NodeKind.QUERY)
    assert queries_before
    assert all(node.status is NodeStatus.DONE for node in queries_before)

    # Simulated restart: a new process, a new manager over the same database.
    second = make_manager(thread_db, web)
    await second.repo.verify_schema()
    resumed = await second.resume(record.id, owner_key_id=None, force=True)
    assert resumed.state in (ThreadState.QUEUED, ThreadState.PLANNING)
    result = await second.run(record.id, owner_key_id=None)

    assert result["state"] == "completed"
    assert len(web.search_calls) == searches_before
    queries_after = await second.repo.list_nodes(
        record.id, owner_key_id=None, kind=NodeKind.QUERY)
    assert {node.id for node in queries_after} == {
        node.id for node in queries_before}


async def test_startup_resumes_only_pauses_that_opted_in(
    thread_db: Database, web: FakeWeb
) -> None:
    """A CLI kill resumes on restart; an API pause stays paused."""
    first = make_manager(thread_db, web)
    await first.repo.verify_schema()
    killed = await first.create("Research churn drivers", start=False)
    await first.pause(killed.id, owner_key_id=None, resume_on_start=True)
    paused = await first.create("Research pricing", start=False)
    await first.pause(paused.id, owner_key_id=None)

    second = make_manager(thread_db, web)
    await second.repo.verify_schema()
    resumed = await second.startup()

    assert resumed == [killed.id]
    assert (await second.get(killed.id, owner_key_id=None)).state in (
        ThreadState.QUEUED, ThreadState.PLANNING)
    assert (await second.get(paused.id, owner_key_id=None)).state is (
        ThreadState.PAUSED)
    # The periodic sweep must not restart a thread the user paused.
    sweepable = await second.repo.resumable(include_paused=False)
    assert paused.id not in {record.id for record in sweepable}


async def test_five_concurrent_threads_are_isolated(
    thread_db: Database, web: FakeWeb
) -> None:
    web.delay = 0.01
    manager = make_manager(thread_db, web, max_concurrent_queries=4)
    await manager.repo.verify_schema()

    questions = [f"competitor analysis number {index}" for index in range(5)]
    records = [
        await manager.create(question, start=False)
        for question in questions
    ]
    results = await asyncio.gather(*(
        manager.run(record.id, owner_key_id=None) for record in records
    ))

    assert all(result["state"] == "completed" for result in results)
    for record, question in zip(records, questions):
        payload = await manager.result(record.id, owner_key_id=None)
        answer = payload["result"]["answer"]
        urls = [citation["url"] for citation in payload["result"]["citations"]]
        assert urls, answer
        nodes = await manager.repo.list_nodes(record.id, owner_key_id=None)
        assert nodes and all(node.thread_id == record.id for node in nodes)
        # No thread's answer can cite another thread's slug.
        own = "".join(
            ch if ch.isalnum() else "-" for ch in question.lower())[:40]
        assert any(own in url for url in urls)


async def test_owner_scoping(manager: ThreadManager, web: FakeWeb) -> None:
    record = await manager.create("Private question", owner_key_id="key-a",
                                  start=False)
    assert await manager.repo.get(record.id, owner_key_id="key-b") is None
    assert await manager.repo.get(record.id, owner_key_id="key-a") is not None
    with pytest.raises(ThreadNotFound):
        await manager.status(record.id, owner_key_id="key-b")

    # A run cannot be driven through someone else's namespace either.
    with pytest.raises(ThreadNotFound):
        await manager.run(record.id, owner_key_id="key-b")


async def test_steering_a_completed_thread_conflicts(
    manager: ThreadManager, web: FakeWeb
) -> None:
    record = await manager.create("Short question", start=False)
    await manager.run(record.id, owner_key_id=None)
    with pytest.raises(ThreadConflict):
        await manager.steer(record.id, "add query: more", owner_key_id=None)


async def test_lease_prevents_double_drive(
    thread_db: Database, web: FakeWeb
) -> None:
    first = make_manager(thread_db, web)
    second = make_manager(thread_db, web)
    await first.repo.verify_schema()
    await second.repo.verify_schema()
    web.gate = asyncio.Event()

    record = await first.create("Research leasing", start=False)
    running = asyncio.create_task(first.run(record.id, owner_key_id=None))
    await asyncio.wait_for(web.search_started.wait(), timeout=5)

    payload = await second.run(record.id, owner_key_id=None)
    assert payload.get("already_running") is True

    web.gate.set()
    await asyncio.wait_for(running, timeout=10)
    with pytest.raises(ThreadConflict):
        await second.resume(record.id, owner_key_id=None)


async def test_failed_search_is_recorded_not_fatal(
    manager: ThreadManager, web: FakeWeb
) -> None:
    web.fail_search = True
    record = await manager.create("Research failure modes", start=False)
    result = await manager.run(record.id, owner_key_id=None)
    assert result["state"] == "completed"
    assert result["result_status"] == "blocked"
    nodes = await manager.repo.list_nodes(
        record.id, owner_key_id=None, kind=NodeKind.QUERY)
    assert all(node.status is NodeStatus.FAILED for node in nodes)
    assert all(node.error and "search backend unavailable" in node.error
               for node in nodes)


# --------------------------------------------------------------------- parser


@pytest.mark.parametrize(("text", "action"), [
    ("stop and return what you have", SteeringAction.STOP),
    ("that's enough for now", SteeringAction.STOP),
    ("pause this for later", SteeringAction.PAUSE),
    ("cancel the whole thing", SteeringAction.CANCEL),
    ("add source https://example.com/report", SteeringAction.ADD_SOURCE),
    ("use this source: https://example.com/report", SteeringAction.ADD_SOURCE),
    ("narrow to India only", SteeringAction.NARROW),
    ("focus on enterprise buyers", SteeringAction.NARROW),
    ("add query: pricing pressure in 2026", SteeringAction.ADD_QUERY),
    ("search for regulatory risk", SteeringAction.ADD_QUERY),
    ("remember that the CEO changed", SteeringAction.NOTE),
])
def test_instruction_parser(text: str, action: SteeringAction) -> None:
    assert parse_instruction(text).action is action


def test_parser_normalises_values() -> None:
    assert parse_instruction("narrow to India only").value == "India"
    assert parse_instruction(
        "add source https://example.com/a.").value == "https://example.com/a"
    assert parse_instruction("stop!").value == "stop!"


def test_explicit_action_is_validated() -> None:
    assert parse_action("add_source", "https://example.com/x").action is (
        SteeringAction.ADD_SOURCE)
    with pytest.raises(ThreadValidationError):
        parse_action("add_source", "not a url")
    with pytest.raises(ThreadValidationError):
        parse_action("explode", "do it")
    assert parse_action("auto", "narrow to EU only").action is (
        SteeringAction.NARROW)


def test_instruction_limits() -> None:
    with pytest.raises(ThreadValidationError):
        normalise_instruction("   ")
    with pytest.raises(ThreadValidationError):
        normalise_instruction("x" * 50, max_chars=10)
    assert normalise_instruction("  add\n a   source ") == "add a source"


# ------------------------------------------------------------------ MCP Tasks


class FakeMCPServer:
    def __init__(self, runtime: Any, threads: ThreadManager) -> None:
        self.runtime = runtime
        self.threads = threads
        self.task_owner = "mcp"


async def _mcp_fixture(
    thread_db: Database, runtime_settings: Any, web: FakeWeb,
) -> Any:
    registry = HandlerRegistry()
    manager = make_manager(thread_db, web)
    await manager.repo.verify_schema()
    register_thread_handlers(registry, manager=manager)
    runtime = await make_runtime(thread_db, registry, runtime_settings)
    manager.bind_runtime(runtime)
    return runtime, manager, FakeMCPServer(runtime, manager)


async def _poll_task(server: FakeMCPServer, task_id: str) -> Dict[str, Any]:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        payload = await tasks_extension.handle(
            server, "tasks/get", {"taskId": task_id})
        if payload["status"] in ("completed", "failed", "cancelled"):
            return payload
        await asyncio.sleep(0.02)
    raise AssertionError("task did not reach a terminal state")


async def test_mcp_create_poll_cancel_via_tasks_extension(
    thread_db: Database, runtime_settings: Any, web: FakeWeb
) -> None:
    runtime, manager, server = await _mcp_fixture(
        thread_db, runtime_settings, web)
    try:
        record = await manager.create(
            "Research top 5 competitors", owner_key_id="mcp")
        assert record.runtime_task_id

        payload = await _poll_task(server, record.runtime_task_id)
        assert payload["status"] == "completed"
        assert payload["threadId"] == record.id
        assert payload["thread"]["state"] == "completed"
        assert payload["result"]["answer"]

        # tasks/update is the steering entry point for a live thread.
        web.gate = asyncio.Event()
        web.search_started = asyncio.Event()
        second = await manager.create("Research pricing", owner_key_id="mcp")
        await asyncio.wait_for(web.search_started.wait(), timeout=5)
        updated = await tasks_extension.handle(server, "tasks/update", {
            "taskId": second.runtime_task_id,
            "inputResponses": [
                {"instruction": "add query: margin pressure"},
                "narrow to India only",
            ],
        })
        assert len(updated["steering"]) == 2
        web.gate.set()
        await _poll_task(server, second.runtime_task_id)
        nodes = await manager.repo.list_nodes(second.id, owner_key_id="mcp")
        assert any("margin pressure" in node.text for node in nodes)

        # tasks/cancel makes the thread terminal, not merely interrupted.
        web.gate = asyncio.Event()
        web.search_started = asyncio.Event()
        third = await manager.create("Research cancellation", owner_key_id="mcp")
        await asyncio.wait_for(web.search_started.wait(), timeout=5)
        cancelled = await tasks_extension.handle(
            server, "tasks/cancel", {"taskId": third.runtime_task_id})
        assert cancelled["thread"]["state"] == "cancelled"
        web.gate.set()
        await _poll_task(server, third.runtime_task_id)
        stored = await manager.get(third.id, owner_key_id="mcp")
        assert stored.state is ThreadState.CANCELLED
    finally:
        await runtime.stop()


async def test_mcp_tasks_get_does_not_leak_other_owners(
    thread_db: Database, runtime_settings: Any, web: FakeWeb
) -> None:
    runtime, manager, server = await _mcp_fixture(
        thread_db, runtime_settings, web)
    try:
        record = await manager.create("Someone else's question", owner_key_id="other")
        with pytest.raises(TaskNotFound):
            await tasks_extension.handle(
                server, "tasks/get", {"taskId": record.runtime_task_id})
    finally:
        await runtime.stop()


# -------------------------------------------------------------- CLI plumbing


def test_cli_unknown_first_token_spawns(monkeypatch: Any) -> None:
    from jiro import cli_thread

    captured: List[Any] = []
    monkeypatch.setattr(
        cli_thread, "_spawn",
        lambda question, **kwargs: captured.append((question, kwargs)))
    result = CliRunner().invoke(
        cli_thread.thread_app, ["Research top 5 competitors"])
    assert result.exit_code == 0, result.output
    assert captured and captured[0][0] == "Research top 5 competitors"


def test_cli_named_subcommand_is_not_spawn(monkeypatch: Any) -> None:
    from jiro import cli_thread

    captured: List[Any] = []
    monkeypatch.setattr(
        cli_thread, "_spawn",
        lambda question, **kwargs: captured.append((question, kwargs)))
    monkeypatch.setattr(
        cli_thread, "_with_threads",
        lambda action, **kwargs: action(SimpleNamespace(
            status=lambda *a, **k: _async_value({"thread_id": "thr_x"}))))

    async def _async_value(value: Any) -> Any:
        return value

    result = CliRunner().invoke(
        cli_thread.thread_app, ["status", "thr_x", "--json"])
    assert result.exit_code == 0, result.output
    assert captured == []


# ------------------------------------------------------------ config / schema


def test_config_clamps_and_rejects() -> None:
    config = thread_config(max_nodes=10_000, lease_ttl_seconds=0.1)
    assert config.max_nodes == 200
    assert config.lease_ttl_seconds == 30.0
    with pytest.raises(ThreadValidationError):
        ThreadConfig.from_settings({"threads": {"max_nodes": "many"}})


async def test_schema_is_installed_and_verified(thread_db: Database) -> None:
    repo = ThreadRepository(thread_db)
    await repo.verify_schema()
    rows = await thread_db.fetchall(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
        " AND name LIKE 'research_thread%'")
    assert {row["name"] for row in rows} == {
        "research_threads",
        "research_thread_nodes",
        "research_thread_steering",
    }


async def test_build_thread_manager_disables_on_bad_config(
    thread_db: Database,
) -> None:
    manager = build_thread_manager(
        {"threads": {"enabled": False}}, thread_db)
    assert manager is None


async def test_prepare_rejects_missing_schema(tmp_path: Any) -> None:
    from jiro.db import Database as FreshDatabase

    database = FreshDatabase(str(tmp_path / "empty.db"))
    await database.connect()
    try:
        manager = ThreadManager(database)
        # Drop the additive tables to prove startup fails closed.
        for table in ("research_thread_steering", "research_thread_nodes",
                      "research_threads"):
            await database.execute(f"DROP TABLE IF EXISTS {table}")
        with pytest.raises(Exception):
            await prepare_thread_manager(manager)
    finally:
        await database.close()
