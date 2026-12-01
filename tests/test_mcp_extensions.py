"""Tests for the MCP 2026-07-28 extensions.

Tasks and events are exercised against a small fake runtime so the tests stay
hermetic; skills and apps are pure package data.
"""

from __future__ import annotations

import dataclasses

import pytest

from jiro.mcp import JiroMCPServer
from jiro.mcp.extensions import APPS, EVENTS, SKILLS, TASKS
from jiro.runtime.errors import TaskNotFound
from jiro.runtime.types import (
    EventType,
    TaskEvent,
    TaskLimits,
    TaskRecord,
    TaskState,
)


def _record(task_id: str = "tsk_1", state: TaskState = TaskState.QUEUED,
            result: dict | None = None) -> TaskRecord:
    return TaskRecord(
        id=task_id,
        type="search",
        state=state,
        owner_key_id="mcp",
        idempotency_key=None,
        input={"query": "nexus"},
        result=result,
        result_ref=None,
        error_code=None,
        error_message=None,
        attempts=0,
        limits=TaskLimits(),
        deadline_at=None,
        lease_owner=None,
        lease_expires_at=None,
        cancel_requested=False,
        available_at=None,
        created_at=1_700_000_000.0,
        updated_at=1_700_000_010.0,
        started_at=None,
        completed_at=None,
    )


class FakeRuntime:
    def __init__(self, *records: TaskRecord) -> None:
        self.records = {record.id: record for record in records}
        self.task_events = {
            record.id: [
                TaskEvent(task_id=record.id, type=EventType.SUBMITTED, ts=1.0),
                TaskEvent(task_id=record.id, type=EventType.CLAIMED, ts=2.0, attempt=1),
            ]
            for record in records
        }

    async def get(self, task_id: str, *, owner_key_id=None, enforce_owner=True):
        try:
            return self.records[task_id]
        except KeyError:
            raise TaskNotFound(f"no such task: {task_id}")

    async def list(self, *, owner_key_id, limit=50, offset=0, states=None):
        return list(self.records.values())[offset:offset + limit]

    async def events(self, task_id: str, *, owner_key_id=None, limit=100):
        return self.task_events.get(task_id, [])[:limit]

    async def cancel(self, task_id: str, *, owner_key_id=None):
        record = self.records[task_id]
        cancelled = dataclasses.replace(
            record, state=TaskState.CANCELLED, cancel_requested=True,
            completed_at=1_700_000_020.0)
        self.records[task_id] = cancelled
        return cancelled


def _meta(*extension_ids: str) -> dict:
    return {
        "io.modelcontextprotocol/clientCapabilities": {
            "extensions": {name: {} for name in extension_ids}
        }
    }


async def _call(server, method: str, params: dict | None = None, msg_id: int = 1):
    return await server.dispatch({
        "jsonrpc": "2.0", "id": msg_id, "method": method,
        "params": params or {},
    })


@pytest.fixture
def server(settings):
    srv = JiroMCPServer(settings)
    srv.runtime = FakeRuntime(
        _record(state=TaskState.QUEUED),
        _record("tsk_done", state=TaskState.SUCCEEDED, result={"answer": 42}),
    )
    return srv


# --------------------------------------------------------------- discovery

@pytest.mark.asyncio
async def test_discover_advertises_all_extensions(server):
    result = (await _call(server, "server/discover"))["result"]
    advertised = result["capabilities"]["extensions"]
    assert set(advertised) == {TASKS, EVENTS, SKILLS, APPS}


# ------------------------------------------------------------------ skills

@pytest.mark.asyncio
async def test_skills_list_has_manifest_hashes(server):
    result = (await _call(server, "skills/list"))["result"]
    assert len(result["skills"]) >= 3
    assert result["resultType"] == "complete"
    for skill in result["skills"]:
        assert skill["manifest"].startswith("sha256:")
        assert len(skill["manifest"]) == len("sha256:") + 64
        assert skill["resources"] == [f"skill://{skill['name']}/SKILL.md"]


@pytest.mark.asyncio
async def test_skills_get_returns_markdown(server):
    result = (await _call(server, "skills/get", {"name": "web-research"}))["result"]
    assert result["name"] == "web-research"
    assert result["mimeType"] == "text/markdown"
    assert "# Web research" in result["content"]


@pytest.mark.asyncio
async def test_skills_get_unknown_name_is_invalid_params(server):
    resp = await _call(server, "skills/get", {"name": "nope"})
    assert resp["error"]["code"] == -32602
    assert "web-research" in resp["error"]["data"]["available"]


@pytest.mark.asyncio
async def test_skill_is_readable_as_a_resource(server):
    result = (await _call(server, "resources/read", {
        "uri": "skill://web-research/SKILL.md"}))["result"]
    content = result["contents"][0]
    assert content["mimeType"] == "text/markdown"
    assert "# Web research" in content["text"]
    assert content["_meta"]["manifest"].startswith("sha256:")


# -------------------------------------------------------------------- apps

@pytest.mark.asyncio
async def test_ui_app_is_listed_and_readable(server):
    listed = (await _call(server, "resources/list"))["result"]["resources"]
    app = next(item for item in listed if item["uri"] == "ui://jiro/search.html")
    assert app["mimeType"] == "text/html;profile=mcp-app"

    result = (await _call(server, "resources/read", {
        "uri": "ui://jiro/search.html"}))["result"]
    content = result["contents"][0]
    assert content["uri"] == "ui://jiro/search.html"
    assert "<!doctype html>" in content["text"].lower()


# ------------------------------------------------------------------- tasks

@pytest.mark.asyncio
async def test_tasks_get_maps_state(server):
    result = (await _call(server, "tasks/get", {
        "taskId": "tsk_1", "_meta": _meta(TASKS)}))["result"]
    assert result["taskId"] == "tsk_1"
    assert result["status"] == "working"
    assert result["resultType"] == "complete"


@pytest.mark.asyncio
async def test_tasks_get_includes_result_when_completed(server):
    result = (await _call(server, "tasks/get", {
        "taskId": "tsk_done", "_meta": _meta(TASKS)}))["result"]
    assert result["status"] == "completed"
    assert result["result"] == {"answer": 42}


@pytest.mark.asyncio
async def test_tasks_cancel_returns_cancelled(server):
    result = (await _call(server, "tasks/cancel", {
        "taskId": "tsk_1", "_meta": _meta(TASKS)}))["result"]
    assert result["status"] == "cancelled"
    assert result["cancelRequested"] is True


@pytest.mark.asyncio
async def test_tasks_update_accepts_input_responses(server):
    result = (await _call(server, "tasks/update", {
        "taskId": "tsk_1",
        "inputResponses": [{"requestId": "r1", "value": "yes"}],
        "_meta": _meta(TASKS),
    }))["result"]
    assert result["inputResponsesAccepted"] == 1
    assert result["pendingInputRequests"] == 0
    assert result["taskId"] == "tsk_1"


@pytest.mark.asyncio
async def test_tasks_update_rejects_non_array(server):
    resp = await _call(server, "tasks/update", {
        "taskId": "tsk_1", "inputResponses": {"value": "yes"}})
    assert resp["error"]["code"] == -32602


@pytest.mark.asyncio
async def test_tasks_get_unknown_id_is_an_error(server):
    resp = await _call(server, "tasks/get", {"taskId": "tsk_missing"})
    assert "no such task" in resp["error"]["message"]


# ------------------------------------------------------------------ events

@pytest.mark.asyncio
async def test_events_list_exposes_lifecycle_types(server):
    result = (await _call(server, "events/list"))["result"]
    assert "task.submitted" in result["eventTypes"]
    assert "task.succeeded" in result["eventTypes"]
    assert result["streamMode"] == "long-poll"


@pytest.mark.asyncio
async def test_events_poll_returns_task_events(server):
    result = (await _call(server, "events/poll", {
        "taskId": "tsk_1", "_meta": _meta(EVENTS)}))["result"]
    assert [event["type"] for event in result["events"]] == [
        "task.submitted", "task.claimed"]
    assert result["nextCursor"] == result["events"][-1]["cursor"]


@pytest.mark.asyncio
async def test_events_poll_respects_cursor(server):
    result = (await _call(server, "events/poll", {
        "taskId": "tsk_1", "after": 1.5}))["result"]
    assert [event["type"] for event in result["events"]] == ["task.claimed"]


@pytest.mark.asyncio
async def test_events_stream_returns_immediately_without_wait(server):
    result = (await _call(server, "events/stream", {
        "taskId": "tsk_1", "waitMs": 0}))["result"]
    assert result["waitedMs"] == 0
    assert len(result["events"]) == 2


@pytest.mark.asyncio
async def test_events_subscribe_is_stateless(server):
    result = (await _call(server, "events/subscribe", {
        "taskId": "tsk_1", "cursor": 1.0}))["result"]
    assert result["subscriptionId"].startswith("sub_")
    assert result["transport"] == "poll"
    assert result["cursor"] == "1.000000"
    assert "task.submitted" in result["types"]


@pytest.mark.asyncio
async def test_events_subscribe_rejects_unknown_type(server):
    resp = await _call(server, "events/subscribe", {"types": ["task.bogus"]})
    assert resp["error"]["code"] == -32602
    assert resp["error"]["data"]["unknown"] == ["task.bogus"]


# ------------------------------------------------------------------ gating

@pytest.mark.asyncio
async def test_explicitly_undeclared_extension_is_hidden(server):
    resp = await _call(server, "tasks/get", {
        "taskId": "tsk_1", "_meta": _meta(EVENTS)})
    assert resp["error"]["code"] == -32601
    assert resp["error"]["data"]["extension"] == TASKS


@pytest.mark.asyncio
async def test_absent_client_capabilities_are_treated_as_unspecified(server):
    result = (await _call(server, "tasks/get", {"taskId": "tsk_1"}))["result"]
    assert result["taskId"] == "tsk_1"
