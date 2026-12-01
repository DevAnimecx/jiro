"""T12: MCP Apps dashboard, template, actions and audit path."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest
import pytest_asyncio

from jiro.ai.tools import mcp_tools
from jiro.config import Settings
from jiro.db import Database
from jiro.mcp import apps_extension
from jiro.mcp.apps import (
    ACTIONS,
    DASHBOARD_URI,
    MIME_TYPE,
    cache_stats,
    dashboard_html,
    handle_action,
    snapshot,
    template,
)
from jiro.mcp.apps.actions import add_watch, kill_thread, run_benchmark
from jiro.mcp.server import JiroMCPServer, MCPError, ProgressReporter
from jiro.memory.trust import TrustStore

APPS_DIR = Path(__file__).resolve().parents[1] / "jiro" / "mcp" / "apps"


class FakeOrchestrator:
    def __init__(self) -> None:
        self.live_calls: List[bool] = []

    async def engines_info(self) -> List[Dict[str, Any]]:
        return [{"name": f"engine{i}"} for i in range(9)]

    async def health_check(self, live: bool = False) -> Dict[str, Any]:
        self.live_calls.append(live)
        return {f"engine{i}": {"ok": i != 8} for i in range(9)}


class FakeThreads:
    def __init__(self) -> None:
        self.cancelled: List[str] = []

    async def list(self, *, owner_key_id: str, limit: int):
        return [SimpleNamespace(to_status=lambda i=i: {
            "id": f"thread_{i}",
            "status": "running" if i == 0 else "completed",
            "question": f"Question {i}",
        }) for i in range(3)][:limit]

    async def cancel(self, thread_id: str, *, owner_key_id: str) -> None:
        self.cancelled.append(thread_id)

    async def status(self, thread_id: str, *, owner_key_id: str):
        return {"id": thread_id, "status": "cancelled"}


class FakeWatch:
    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []

    async def create(self, kind, target, *, owner_key_id, interval_seconds, alert):
        self.calls.append({
            "kind": kind,
            "target": target,
            "owner_key_id": owner_key_id,
            "interval_seconds": interval_seconds,
            "alert": alert,
        })
        return SimpleNamespace(to_dict=lambda: {
            "id": "watch_1", "kind": str(kind), "target": target})


class FakeCache:
    _hits = 7
    _misses = 3


class FakeServer:
    def __init__(self, db: Optional[Database] = None) -> None:
        self.orchestrator = FakeOrchestrator()
        self.threads = FakeThreads()
        self.watch = FakeWatch()
        self.cache = FakeCache()
        self.db = db
        self.task_owner = "mcp"
        self.settings = Settings()


@pytest_asyncio.fixture
async def db(tmp_path):
    database = Database(str(tmp_path / "jiro.db"))
    await database.connect()
    yield database
    await database.close()


class TestTemplate:
    def test_template_is_valid_json(self) -> None:
        payload = json.loads((APPS_DIR / "template.json").read_text(encoding="utf-8"))
        assert payload["uri"] == DASHBOARD_URI
        assert payload["mimeType"] == MIME_TYPE
        assert payload["protocol"] == "io.modelcontextprotocol/ui"
        assert payload["permissions"]["network"] is False
        assert payload["permissions"]["storage"] is False
        assert payload["security"]["externalResources"] == []

    def test_template_actions_match_the_handler(self) -> None:
        payload = json.loads((APPS_DIR / "template.json").read_text(encoding="utf-8"))
        ids = {action["id"] for action in payload["actions"]}
        assert ids == set(ACTIONS)
        for action in payload["actions"]:
            assert action["tool"] == "dashboard"

    def test_template_is_packaged_and_readable(self) -> None:
        payload = template()
        assert payload["uri"] == DASHBOARD_URI
        assert payload["name"] == "Jiro Dashboard"

    def test_dashboard_html_is_packaged(self) -> None:
        html = dashboard_html()
        assert html.startswith("<!doctype html>")
        assert "Jiro control room" in html


class TestDashboardHTML:
    def test_panel_has_the_four_sections(self) -> None:
        html = (APPS_DIR / "dashboard.html").read_text(encoding="utf-8")
        for marker in ('id="engines"', 'id="threads"', 'id="cache-rate"', 'id="trust"'):
            assert marker in html
        for label in ("Kill thread", "Add watch", "Run benchmark", "Refresh"):
            assert label in html

    def test_panel_calls_the_dashboard_tool_only(self) -> None:
        html = (APPS_DIR / "dashboard.html").read_text(encoding="utf-8")
        assert 'callTool("dashboard"' in html
        assert "window.mcp.request" in html
        assert "<script src" not in html
        assert "<link" not in html
        assert "fetch(" not in html
        assert "XMLHttpRequest" not in html

    def test_panel_escapes_data_through_text_content(self) -> None:
        html = (APPS_DIR / "dashboard.html").read_text(encoding="utf-8")
        assert "textContent" in html
        assert "innerHTML" not in html


class TestSnapshot:
    async def test_snapshot_reports_all_four_sources(self, db: Database) -> None:
        store = TrustStore(db)
        for index in range(6):
            await store.record(f"domain{index}.example", outcome="good")
        data = await snapshot(FakeServer(db))
        assert data["engine_count"] == 9
        assert data["engines_ok"] == 8
        assert len(data["engines"]) == 9
        assert len(data["threads"]) == 3
        assert data["thread_count"] == 3
        assert data["cache"]["hit_rate"] == 0.7
        assert len(data["trust"]) == 5
        assert data["version"]

    async def test_snapshot_survives_missing_infrastructure(self) -> None:
        server = SimpleNamespace(orchestrator=None, threads=None, db=None, cache=None)
        data = await snapshot(server)
        assert data["engines"] == []
        assert data["threads"] == []
        assert data["trust"] == []
        assert data["cache"]["hit_rate"] == 0

    def test_cache_stats_computes_the_rate(self) -> None:
        stats = cache_stats(FakeServer())
        assert stats["hits"] == 7
        assert stats["misses"] == 3
        assert stats["requests"] == 10
        assert stats["hit_rate"] == 0.7


class TestActions:
    async def test_kill_thread_uses_the_manager(self) -> None:
        server = FakeServer()
        result = await kill_thread(server, "thread_1")
        assert server.threads.cancelled == ["thread_1"]
        assert result["thread"]["status"] == "cancelled"

    async def test_kill_thread_requires_an_id(self) -> None:
        with pytest.raises(ValueError, match="thread_id"):
            await kill_thread(FakeServer(), "")

    async def test_add_watch_infers_the_kind(self) -> None:
        server = FakeServer()
        await add_watch(server, "https://example.com/pricing")
        assert server.watch.calls[0]["kind"] == "url"
        await add_watch(server, "new AI regulation")
        assert server.watch.calls[1]["kind"] == "topic"
        assert server.watch.calls[1]["owner_key_id"] == "mcp"

    async def test_benchmark_is_no_network(self) -> None:
        server = FakeServer()
        result = await run_benchmark(server)
        assert result["status"] == "ok"
        assert result["rounds"] == 3
        assert result["p50_ms"] >= 0
        assert server.orchestrator.live_calls == [False, False, False]

    async def test_handle_action_audits_success(self) -> None:
        seen: List[Any] = []
        await handle_action(
            FakeServer(), "kill_thread", {"thread_id": "thread_1"},
            audit=lambda *args: seen.append(args))
        assert seen[0][0] == "kill_thread"
        assert seen[0][1] == "thread_1"
        assert seen[0][2] == "ok"

    async def test_handle_action_audits_failure(self) -> None:
        seen: List[Any] = []
        with pytest.raises(ValueError):
            await handle_action(
                FakeServer(), "kill_thread", {"thread_id": ""},
                audit=lambda *args: seen.append(args))
        assert seen[0][2] == "error"

    async def test_unknown_action_is_refused(self) -> None:
        with pytest.raises(ValueError, match="unknown dashboard action"):
            await handle_action(FakeServer(), "drop_database", {})


class TestTool:
    def test_dashboard_is_published(self) -> None:
        tools = {tool["name"]: tool for tool in mcp_tools()}
        assert "dashboard" in tools
        schema = tools["dashboard"]["inputSchema"]
        assert schema["properties"]["action"]["default"] == "render"
        assert "kill_thread" in schema["properties"]["action"]["enum"]

    def test_render_returns_an_app_resource(self) -> None:
        server = JiroMCPServer(Settings())
        result = asyncio_run(server._tool_dashboard(
            {"action": "render"}, ProgressReporter()))
        kinds = [item["type"] for item in result["content"]]
        assert kinds == ["text", "resource"]
        resource = result["content"][1]["resource"]
        assert resource["uri"] == DASHBOARD_URI
        assert resource["mimeType"] == MIME_TYPE
        assert "Jiro control room" in resource["text"]
        assert result["structuredContent"]["template"]["uri"] == DASHBOARD_URI

    def test_data_action_is_structured_json(self, db: Database) -> None:
        server = JiroMCPServer(Settings())
        server.orchestrator = FakeOrchestrator()
        server.threads = FakeThreads()
        server.cache = FakeCache()
        server.db = db
        result = asyncio_run(server._tool_dashboard(
            {"action": "data"}, ProgressReporter()))
        payload = result["structuredContent"]
        assert payload["engine_count"] == 9
        assert payload["thread_count"] == 3
        assert payload["cache"]["hit_rate"] == 0.7

    def test_unknown_action_raises_mcp_error(self) -> None:
        server = JiroMCPServer(Settings())
        with pytest.raises(MCPError, match="unknown dashboard action"):
            asyncio_run(server._tool_dashboard(
                {"action": "drop_database"}, ProgressReporter()))

    def test_kill_thread_action_goes_through_the_tool(self) -> None:
        server = JiroMCPServer(Settings())
        server.threads = FakeThreads()
        result = asyncio_run(server._tool_dashboard(
            {"action": "kill_thread", "thread_id": "thread_9"},
            ProgressReporter()))
        assert result["structuredContent"]["thread_id"] == "thread_9"
        assert server.threads.cancelled == ["thread_9"]


class TestAppResource:
    def test_dashboard_resource_is_served(self) -> None:
        resource = apps_extension.read_app(DASHBOARD_URI)
        assert resource is not None
        content = resource["contents"][0]
        assert content["mimeType"] == MIME_TYPE
        assert "Jiro control room" in content["text"]

    def test_dashboard_is_listed_with_the_other_apps(self) -> None:
        names = {item["uri"] for item in apps_extension.app_resources()}
        assert DASHBOARD_URI in names
        assert "ui://jiro/search.html" in names


def asyncio_run(coroutine):
    import asyncio

    return asyncio.run(coroutine)
