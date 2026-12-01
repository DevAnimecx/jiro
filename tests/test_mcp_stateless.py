"""Tests for the stateless MCP 2026-07-28 revision.

The defining property of this revision is that a request carries everything
needed to answer it: no ``initialize`` handshake, no ``Mcp-Session-Id``, no
server-side per-client state. These tests pin that behaviour at both the
dispatch layer and the HTTP envelope.
"""

from __future__ import annotations

import pytest

from jiro.mcp import JiroMCPServer, PROTOCOL_VERSION
from jiro.mcp.discover import build_discover_result

STATELESS_META = {"io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION}


def _stateless(method: str, *, msg_id: int = 1, params: dict | None = None,
               **extra_params) -> dict:
    merged = dict(params or {})
    merged.update(extra_params)
    merged["_meta"] = dict(merged.get("_meta") or STATELESS_META)
    return {"jsonrpc": "2.0", "id": msg_id, "method": method, "params": merged}


def _headers(method: str, name: str | None = None) -> dict:
    headers = {"MCP-Protocol-Version": PROTOCOL_VERSION}
    headers["Mcp-Method"] = method
    if name is not None:
        headers["Mcp-Name"] = name
    return headers


@pytest.fixture
def http_client(settings, monkeypatch):
    from starlette.testclient import TestClient

    from jiro.server import create_app

    monkeypatch.setenv("JIRO_MCP_SSE_MAX_LIFETIME", "3")
    settings.raw.setdefault("server", {})["host"] = "127.0.0.1"
    settings.raw["server"]["port"] = 18000
    settings.raw["scraping"]["robots_txt"] = {"enabled": False}

    app = create_app(settings)
    with TestClient(app) as client:
        yield client


# --------------------------------------------------------------- discovery

@pytest.mark.asyncio
async def test_server_discover_does_not_require_initialize(settings):
    server = JiroMCPServer(settings)
    resp = await server.dispatch(_stateless("server/discover"))

    result = resp["result"]
    assert result["protocolVersion"] == PROTOCOL_VERSION
    assert PROTOCOL_VERSION in result["supportedVersions"]
    assert result["serverInfo"]["name"] == "jiro"
    assert "tools" in result["capabilities"]
    assert "extensions" in result["capabilities"]
    assert "tools" not in result, "discovery must not embed the tool catalog"
    assert result["resultType"] == "complete"
    assert result["ttlMs"] > 0


def test_discover_result_carries_cache_metadata():
    result = build_discover_result(instructions="hello")
    assert result["cacheScope"] == "public"
    assert result["instructions"] == "hello"


@pytest.mark.asyncio
async def test_every_result_declares_result_type(settings):
    server = JiroMCPServer(settings)
    for method in ("ping", "tools/list", "resources/list", "prompts/list"):
        resp = await server.dispatch(_stateless(method))
        assert resp["result"]["resultType"] == "complete", method


@pytest.mark.asyncio
async def test_list_results_are_cacheable(settings):
    server = JiroMCPServer(settings)
    for method in ("tools/list", "resources/list", "prompts/list"):
        result = (await server.dispatch(_stateless(method)))["result"]
        assert result["ttlMs"] > 0, method
        assert result["cacheScope"] == "public", method


# ------------------------------------------------------------ HTTP envelope

def test_stateless_request_creates_no_session(http_client):
    resp = http_client.post(
        "/mcp",
        json=_stateless("ping"),
        headers=_headers("ping"),
    )
    assert resp.status_code == 200
    assert "Mcp-Session-Id" not in resp.headers
    assert resp.headers["MCP-Protocol-Version"] == PROTOCOL_VERSION
    assert resp.json()["result"]["resultType"] == "complete"


def test_stateless_discover_over_http(http_client):
    resp = http_client.post(
        "/mcp",
        json=_stateless("server/discover"),
        headers=_headers("server/discover"),
    )
    assert resp.status_code == 200
    assert resp.json()["result"]["protocolVersion"] == PROTOCOL_VERSION


def test_initialize_is_rejected_in_stateless_mode(http_client):
    resp = http_client.post(
        "/mcp",
        json=_stateless("initialize", protocolVersion=PROTOCOL_VERSION),
        headers=_headers("initialize"),
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == -32601


def test_missing_protocol_header_is_rejected(http_client):
    resp = http_client.post("/mcp", json=_stateless("ping"))
    assert resp.status_code == 400
    assert "MCP-Protocol-Version" in resp.json()["error"]["message"]


def test_protocol_header_must_match_body_meta(http_client):
    body = _stateless("ping")
    body["params"]["_meta"] = {"io.modelcontextprotocol/protocolVersion": "2025-03-26"}
    resp = http_client.post(
        "/mcp", json=body, headers=_headers("ping"))
    assert resp.status_code == 400
    assert "does not match" in resp.json()["error"]["message"]


def test_unsupported_protocol_version_lists_supported(http_client):
    resp = http_client.post(
        "/mcp",
        json=_stateless("ping"),
        headers={**_headers("ping"), "MCP-Protocol-Version": "1999-01-01"},
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["data"]["supported"] == [PROTOCOL_VERSION]


def test_mcp_method_must_match_body(http_client):
    resp = http_client.post(
        "/mcp",
        json=_stateless("ping"),
        headers={**_headers("ping"), "Mcp-Method": "tools/list"},
    )
    assert resp.status_code == 400
    assert "Mcp-Method" in resp.json()["error"]["message"]


def test_tools_call_requires_mcp_name(http_client):
    resp = http_client.post(
        "/mcp",
        json=_stateless("tools/call", name="search", arguments={"query": "x"}),
        headers=_headers("tools/call"),
    )
    assert resp.status_code == 400
    assert "Mcp-Name" in resp.json()["error"]["message"]


def test_tools_call_rejects_name_mismatch(http_client):
    resp = http_client.post(
        "/mcp",
        json=_stateless("tools/call", name="search", arguments={"query": "x"}),
        headers=_headers("tools/call", "scrape"),
    )
    assert resp.status_code == 400
    assert "Mcp-Name" in resp.json()["error"]["message"]


def test_stateless_batch_is_supported(http_client):
    resp = http_client.post(
        "/mcp",
        json=[_stateless("ping", msg_id=1), _stateless("ping", msg_id=2)],
        headers=_headers("ping"),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert [item["id"] for item in body] == [1, 2]


def test_mixed_protocol_versions_in_batch_are_rejected(http_client):
    second = _stateless("ping", msg_id=2)
    second["params"]["_meta"] = {"io.modelcontextprotocol/protocolVersion": "2025-03-26"}
    resp = http_client.post(
        "/mcp",
        json=[_stateless("ping", msg_id=1), second],
        headers=_headers("ping"),
    )
    assert resp.status_code == 400
    assert "mixed" in resp.json()["error"]["message"]


def test_stateless_delete_has_no_session_to_terminate(http_client):
    resp = http_client.delete("/mcp", headers={"MCP-Protocol-Version": PROTOCOL_VERSION})
    assert resp.status_code == 405
    assert "session" in resp.json()["error"]


def test_stateless_get_has_no_notification_stream(http_client):
    resp = http_client.get("/mcp", headers={"MCP-Protocol-Version": PROTOCOL_VERSION})
    assert resp.status_code == 405


# ------------------------------------------------------- legacy dual stack

def test_legacy_initialize_still_works(http_client):
    resp = http_client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26",
                   "clientInfo": {"name": "legacy", "version": "1.0"}},
    })
    assert resp.status_code == 200
    assert "Mcp-Session-Id" in resp.headers
    assert resp.json()["result"]["protocolVersion"] == "2025-03-26"
