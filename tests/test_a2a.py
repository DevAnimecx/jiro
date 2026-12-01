"""T11: agent-to-agent delegation, registry, roles, REST and CLI."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, List, Optional

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from typer.testing import CliRunner

from jiro.a2a import (
    A2AClient,
    A2AError,
    A2ARoleError,
    A2AValidationError,
    AgentCard,
    PeerRegistry,
    Provenance,
    TaskRequest,
    TaskResult,
    choose_tool,
    execute_local,
    extract_engines,
    extract_sources,
    extract_trust,
    normalise_url,
    probe,
    unwrap_tool_result,
    url_from_service,
)
from jiro.a2a.api import router as a2a_router
from jiro.a2a.cli import network_app
from jiro.a2a.discovery import mdns_available
from jiro.a2a.protocol import PROTOCOL, card_from_settings
from jiro.a2a.roles import ROLES, check_tool, normalise_role, normalise_roles, tools_for
from jiro.ai.tools import mcp_tools
from jiro.config import Settings
from jiro.db import Database

CARD = {
    "protocol": PROTOCOL,
    "name": "Jiro social",
    "url": "http://peer-b",
    "version": "0.6.0",
    "instance": "peer-b",
    "roles": ["researcher", "social"],
    "tools": ["search", "social_search"],
    "description": "A peer",
}


def card(**overrides: Any) -> AgentCard:
    payload = {**CARD, **overrides}
    return AgentCard.from_dict(payload)


# --------------------------------------------------------------- protocol


class TestProtocol:
    def test_card_roundtrip(self) -> None:
        original = card()
        restored = AgentCard.from_dict(original.to_dict())
        assert restored == original
        assert restored.protocol == PROTOCOL
        assert "researcher" in restored.roles

    def test_card_requires_a_supported_protocol(self) -> None:
        with pytest.raises(A2AValidationError, match="unsupported protocol"):
            AgentCard.from_dict({**CARD, "protocol": "a2a/0"})

    def test_card_requires_http_url(self) -> None:
        with pytest.raises(A2AValidationError, match="http"):
            AgentCard.from_dict({**CARD, "url": "file:///etc/passwd"})

    def test_card_requires_a_role(self) -> None:
        with pytest.raises(A2AValidationError, match="role"):
            AgentCard.from_dict({**CARD, "roles": []})

    def test_task_roundtrip(self) -> None:
        request = TaskRequest(
            task="find funding", role="social",
            payload={"query": "funding"}, requester="test")
        restored = TaskRequest.from_dict(request.to_dict())
        assert restored == request

    def test_task_requires_text(self) -> None:
        with pytest.raises(A2AValidationError, match="task is required"):
            TaskRequest.from_dict({"task": "  "})

    def test_result_roundtrip_keeps_provenance(self) -> None:
        result = TaskResult(
            task_id="task_1",
            status="ok",
            role="researcher",
            result={"facts": [1]},
            provenance=Provenance(
                instance="peer-b",
                url="http://peer-b",
                role="researcher",
                tools=("search",),
                sources=("https://example.com",),
                trust={"example.com": 0.9},
            ),
        )
        restored = TaskResult.from_dict(result.to_dict())
        assert restored.ok
        assert restored.provenance is not None
        assert restored.provenance.sources == ("https://example.com",)
        assert restored.provenance.trust == {"example.com": 0.9}

    def test_settings_build_the_local_card(self) -> None:
        settings = Settings()
        settings.raw["a2a"]["instance"] = "local"
        settings.raw["a2a"]["roles"] = ["researcher", "monitoring"]
        built = card_from_settings(
            settings, url="http://localhost:8000", version="0.6.0",
            tools=["search", "health_check"])
        assert built.instance == "local"
        assert built.roles == ("researcher", "monitoring")
        assert built.tools == ("search", "health_check")


# --------------------------------------------------------------- roles


class TestRoles:
    def test_every_role_tool_exists(self) -> None:
        names = {tool["name"] for tool in mcp_tools()}
        for role in ROLES.values():
            missing = set(role.tools) - names
            assert not missing, f"{role.name} names unknown tools: {missing}"

    def test_unknown_role_is_rejected(self) -> None:
        with pytest.raises(A2ARoleError, match="unknown role"):
            normalise_role("admin")

    def test_roles_can_be_declared_as_a_csv(self) -> None:
        assert normalise_roles("researcher, social") == ("researcher", "social")
        assert normalise_roles("researcher,researcher") == ("researcher",)

    def test_role_allowlist_is_enforced(self) -> None:
        assert "social_search" not in tools_for("researcher")
        with pytest.raises(A2ARoleError, match="may not call"):
            check_tool("researcher", "social_search")
        assert check_tool("social", "social_search") == "social_search"


# --------------------------------------------------------------- discovery


class TestDiscovery:
    def test_urls_are_normalised(self) -> None:
        assert normalise_url(" http://localhost:8000/ ") == "http://localhost:8000"
        assert normalise_url(
            "http://localhost:8000/.well-known/agent-card.json"
        ) == "http://localhost:8000"
        assert normalise_url("https://box.local:9000/v1/a2a/card") == "https://box.local:9000"

    def test_non_http_urls_are_rejected(self) -> None:
        with pytest.raises(A2AValidationError):
            normalise_url("ftp://example.com")

    def test_mdns_service_to_url(self) -> None:
        assert url_from_service(
            addresses=["192.168.1.8"], port=8001) == "http://192.168.1.8:8001"
        assert url_from_service(
            addresses=["fe80::1"], port=8001) == "http://[fe80::1]:8001"
        assert url_from_service(
            addresses=[], port=8001, name="jiro.local."
        ) == "http://jiro.local:8001"

    def test_mdns_is_optional(self) -> None:
        assert isinstance(mdns_available(), bool)

    async def test_probe_reads_the_card(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == "/.well-known/agent-card.json"
            return httpx.Response(200, json=CARD)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as client:
            result = await probe("http://peer-b", client=client)
        assert result.name == "Jiro social"
        assert result.roles == ("researcher", "social")

    async def test_probe_rejects_a_non_card(self) -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"hello": "world"}))
        ) as client:
            with pytest.raises(A2AValidationError, match="invalid agent card"):
                await probe("http://peer-b", client=client)


class TestRegistry:
    @pytest_asyncio.fixture
    async def registry(self, tmp_path):
        db = Database(str(tmp_path / "jiro.db"))
        await db.connect()
        yield PeerRegistry(db)
        await db.close()

    async def test_add_list_get_remove(self, registry: PeerRegistry) -> None:
        peer = await registry.add(
            "http://127.0.0.1:8001", role="social", name="social box", card=card())
        assert peer.role == "social"
        assert peer.healthy is True
        assert len(await registry.list()) == 1
        assert (await registry.get(peer.id)).url == "http://127.0.0.1:8001"
        assert await registry.remove(peer.id) is True
        assert await registry.list() == []

    async def test_adding_the_same_url_is_idempotent(self, registry: PeerRegistry) -> None:
        first = await registry.add("http://127.0.0.1:8001", role="researcher")
        second = await registry.add("http://127.0.0.1:8001", role="social")
        assert first.id == second.id
        assert len(await registry.list()) == 1
        assert second.role == "social"

    async def test_card_roles_are_checked(self, registry: PeerRegistry) -> None:
        with pytest.raises(A2AValidationError, match="does not advertise"):
            await registry.add(
                "http://peer-b", role="monitoring",
                card=card(roles=["researcher", "social"]))

    async def test_touch_marks_health(self, registry: PeerRegistry) -> None:
        peer = await registry.add("http://127.0.0.1:8001", healthy=False)
        assert peer.healthy is False
        touched = await registry.touch(peer.id, healthy=True, card=card())
        assert touched is not None
        assert touched.healthy is True
        assert touched.version == "0.6.0"


# --------------------------------------------------------------- delegation


class FakeMCP:
    def __init__(
        self,
        payload: Any = None,
        *,
        error: Optional[str] = None,
        delay: float = 0.0,
    ) -> None:
        self.payload = payload if payload is not None else {
            "results": [{
                "title": "Funding report",
                "link": "https://alpha.example/funding",
                "engine": "google",
                "trust": {"alpha.example": 0.91},
            }],
        }
        self.error = error
        self.delay = delay
        self.calls: List[Dict[str, Any]] = []

    async def dispatch(self, message: Dict[str, Any]) -> Dict[str, Any]:
        self.calls.append(message)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            return {
                "jsonrpc": "2.0",
                "id": message["id"],
                "error": {"code": -32000, "message": self.error},
            }
        return {
            "jsonrpc": "2.0",
            "id": message["id"],
            "result": {
                "content": [{
                    "type": "text",
                    "text": json.dumps(self.payload, default=str),
                }],
            },
        }


class TestDelegation:
    def test_unwraps_text_and_structured_content(self) -> None:
        assert unwrap_tool_result({
            "content": [{"type": "text", "text": '{"a": 1}'}]
        }) == {"a": 1}
        assert unwrap_tool_result({
            "content": [{
                "type": "text",
                "text": 'Facts: 1\n\n---\n\n{"facts": [1]}',
            }]
        }) == {"facts": [1]}
        assert unwrap_tool_result({"structuredContent": {"ok": True}}) == {
            "ok": True}

    def test_extracts_sources_engines_and_trust(self) -> None:
        payload = {
            "results": [
                {"link": "https://alpha.example/a", "engine": "google"},
                {"url": "https://beta.example/b", "engine": "bing"},
                {"link": "https://alpha.example/a", "engine": "google"},
            ],
            "trust": {"alpha.example": 0.9, "bad": "nope"},
        }
        assert extract_sources(payload) == (
            "https://alpha.example/a", "https://beta.example/b")
        assert extract_engines(payload) == ("google", "bing")
        assert extract_trust(payload) == {"alpha.example": 0.9}

    def test_tool_selection_follows_the_payload(self) -> None:
        assert choose_tool(TaskRequest(task="x", payload={"sql": "SELECT 1"})) == (
            "web_query", {"sql": "SELECT 1"})
        assert choose_tool(TaskRequest(
            task="x", role="social", payload={"query": "mood"}))[0] == "social_search"
        assert choose_tool(TaskRequest(task="x", role="monitoring"))[0] == "health_check"
        assert choose_tool(TaskRequest(task="x", payload={"query": "q"})) == (
            "search", {"q": "q"})

    def test_explicit_tool_must_be_in_the_role(self) -> None:
        with pytest.raises(A2ARoleError):
            choose_tool(TaskRequest(
                task="x", payload={"tool": "social_search"}))

    async def test_execute_local_returns_provenance(self) -> None:
        server = FakeMCP()
        result = await execute_local(
            server,
            TaskRequest(task="funding", payload={"query": "funding"}),
            instance="peer-b",
            url="http://peer-b",
        )
        assert result.ok
        assert result.role == "researcher"
        assert result.provenance is not None
        assert result.provenance.instance == "peer-b"
        assert result.provenance.tools == ("search",)
        assert result.provenance.engines == ("google",)
        assert result.provenance.sources == ("https://alpha.example/funding",)
        assert server.calls[0]["params"]["name"] == "search"

    async def test_execute_local_reports_a_tool_error(self) -> None:
        result = await execute_local(
            FakeMCP(error="engine offline"),
            TaskRequest(task="funding"),
            instance="peer-b",
            url="http://peer-b",
        )
        assert not result.ok
        assert "engine offline" in result.error
        assert result.provenance is not None

    def test_delegation_depth_is_bounded(self) -> None:
        with pytest.raises(A2AError, match="depth"):
            asyncio.run(execute_local(
                FakeMCP(),
                TaskRequest(task="x"),
                instance="peer-b",
                url="http://peer-b",
                depth=3,
            ))


# --------------------------------------------------------------- REST + two peers


def make_app(
    *,
    instance: str,
    server: Optional[FakeMCP] = None,
    roles: Optional[List[str]] = None,
    db: Optional[Database] = None,
    enabled: bool = True,
) -> FastAPI:
    app = FastAPI()
    settings = Settings()
    settings.raw["server"]["public_url"] = f"http://{instance}"
    settings.raw["a2a"]["instance"] = instance
    settings.raw["a2a"]["roles"] = roles or ["researcher", "social"]
    settings.raw["a2a"]["enabled"] = enabled
    settings.raw["a2a"]["timeout_seconds"] = 5
    settings.raw["auth"]["enabled"] = False
    app.state.settings = settings
    app.state.mcp_server = server or FakeMCP()
    app.state.db = db
    # get_auth_manager resolves this dependency before auth_enabled is checked.
    app.state.auth = object()
    app.include_router(a2a_router)
    return app


class MultiTransport(httpx.AsyncBaseTransport):
    """Route a request to the ASGI app that owns the host in the URL."""

    def __init__(self, apps: Dict[str, FastAPI]) -> None:
        self._transports = {
            host: ASGITransport(app=app) for host, app in apps.items()}

    async def handle_async_request(self, request: httpx.Request):
        transport = self._transports[request.url.host]
        return await transport.handle_async_request(request)


class TestAPI:
    async def test_card_is_published_twice(self) -> None:
        app = make_app(instance="peer-b")
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://peer-b"
        ) as client:
            for path in ("/.well-known/agent-card.json", "/v1/a2a/card"):
                response = await client.get(path)
                assert response.status_code == 200
                payload = response.json()
                assert payload["protocol"] == PROTOCOL
                assert payload["url"] == "http://peer-b"
                assert payload["roles"] == ["researcher", "social"]

    async def test_card_tools_are_real(self) -> None:
        app = make_app(instance="peer-b")
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://peer-b"
        ) as client:
            payload = (await client.get("/v1/a2a/card")).json()
        real = {tool["name"] for tool in mcp_tools()}
        assert set(payload["tools"]) <= real
        assert "search" in payload["tools"]

    async def test_task_runs_and_records_provenance(self) -> None:
        app = make_app(instance="peer-b")
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://peer-b"
        ) as client:
            response = await client.post("/v1/a2a/tasks", json={
                "task": "find funding",
                "role": "researcher",
                "payload": {"query": "funding"},
            })
        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "ok"
        assert payload["provenance"]["instance"] == "peer-b"
        assert payload["provenance"]["sources"] == [
            "https://alpha.example/funding"]

    async def test_unadvertised_role_is_refused(self) -> None:
        app = make_app(instance="peer-b", roles=["researcher"])
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://peer-b"
        ) as client:
            response = await client.post("/v1/a2a/tasks", json={
                "task": "find mood", "role": "social"})
        assert response.status_code == 403

    async def test_tool_outside_the_role_is_refused(self) -> None:
        app = make_app(instance="peer-b")
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://peer-b"
        ) as client:
            response = await client.post("/v1/a2a/tasks", json={
                "task": "x",
                "role": "researcher",
                "payload": {"tool": "social_search", "arguments": {"query": "x"}},
            })
        assert response.status_code == 403

    async def test_disabled_delegation_is_refused(self) -> None:
        app = make_app(instance="peer-b", enabled=False)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://peer-b"
        ) as client:
            response = await client.post(
                "/v1/a2a/tasks", json={"task": "x"})
        assert response.status_code == 403

    async def test_timeout_is_reported(self) -> None:
        app = make_app(instance="peer-b", server=FakeMCP(delay=0.2))
        app.state.settings.raw["a2a"]["timeout_seconds"] = 0.01
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://peer-b"
        ) as client:
            response = await client.post(
                "/v1/a2a/tasks", json={"task": "x"})
        assert response.status_code == 504

    async def test_history_is_recorded(self, tmp_path) -> None:
        db = Database(str(tmp_path / "jiro.db"))
        await db.connect()
        try:
            app = make_app(instance="peer-b", db=db)
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://peer-b"
            ) as client:
                await client.post("/v1/a2a/tasks", json={
                    "task": "funding", "payload": {"query": "funding"}})
                response = await client.get("/v1/a2a/tasks")
            assert response.status_code == 200
            tasks = response.json()["tasks"]
            assert len(tasks) == 1
            assert tasks[0]["role"] == "researcher"
            assert tasks[0]["provenance"]["instance"] == "peer-b"
        finally:
            await db.close()

    async def test_two_instances_discover_and_delegate(self) -> None:
        app_a = make_app(instance="peer-a")
        server_b = FakeMCP()
        app_b = make_app(instance="peer-b", server=server_b)
        transport = MultiTransport({"peer-a": app_a, "peer-b": app_b})
        async with AsyncClient(transport=transport) as client:
            # A discovers B through the card and registers it.
            discovered = await probe("http://peer-b", client=client)
            assert discovered.instance == "peer-b"

            # A delegates to B. The result names B and carries its sources.
            result = await A2AClient(client=client).delegate(
                "http://peer-b",
                TaskRequest(task="find funding", payload={"query": "funding"}),
            )
        assert result.ok
        assert result.provenance is not None
        assert result.provenance.instance == "peer-b"
        assert result.provenance.sources == ("https://alpha.example/funding",)
        assert server_b.calls[0]["params"]["name"] == "search"

    async def test_client_rejects_a_result_without_provenance(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={
                "task_id": "task_1", "status": "ok", "role": "researcher",
                "result": {}, "provenance": None,
            })

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as client:
            with pytest.raises(A2AValidationError, match="provenance"):
                await A2AClient(client=client).delegate(
                    "http://peer-b", TaskRequest(task="x"))

    async def test_client_rejects_a_forged_provenance_url(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={
                "task_id": "task_1", "status": "ok", "role": "researcher",
                "result": {},
                "provenance": {
                    "instance": "peer-b",
                    "url": "http://evil.example",
                    "role": "researcher",
                },
            })

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as client:
            with pytest.raises(A2AValidationError, match="provenance"):
                await A2AClient(client=client).delegate(
                    "http://peer-b", TaskRequest(task="x"))


# --------------------------------------------------------------- CLI


class TestCLI:
    def test_add_list_remove(self, tmp_path) -> None:
        config = tmp_path / "config.yaml"
        config.write_text(
            f"db:\n  path: {json.dumps(str(tmp_path / 'jiro.db'))}\n",
            encoding="utf-8",
        )
        runner = CliRunner()
        added = runner.invoke(network_app, [
            "add", "http://127.0.0.1:8001", "--no-probe",
            "--role", "social", "--name", "social box",
            "--config", str(config),
        ])
        assert added.exit_code == 0, added.output
        listed = runner.invoke(
            network_app, ["list", "--json", "--config", str(config)])
        assert listed.exit_code == 0, listed.output
        peers = json.loads(listed.output)
        assert peers[0]["role"] == "social"
        assert peers[0]["healthy"] is False
        removed = runner.invoke(network_app, [
            "remove", peers[0]["id"], "--config", str(config)])
        assert removed.exit_code == 0, removed.output
        empty = runner.invoke(
            network_app, ["list", "--json", "--config", str(config)])
        assert json.loads(empty.output) == []

    def test_unknown_role_is_reported(self, tmp_path) -> None:
        config = tmp_path / "config.yaml"
        config.write_text(
            f"db:\n  path: {json.dumps(str(tmp_path / 'jiro.db'))}\n",
            encoding="utf-8",
        )
        result = CliRunner().invoke(network_app, [
            "add", "http://127.0.0.1:8001", "--no-probe",
            "--role", "admin", "--config", str(config)])
        assert result.exit_code != 0
