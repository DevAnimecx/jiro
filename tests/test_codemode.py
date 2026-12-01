"""T10: Code Mode manifest, bridge and sandbox."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest
from starlette.requests import Request

from jiro.ai.tools import mcp_tools
from jiro.codemode import (
    Bridge,
    BridgeDenied,
    BridgeError,
    BridgePolicy,
    SandboxPolicy,
    SandboxTimeout,
    SandboxViolation,
    ToolFacade,
    build_manifest,
    run_code,
    validate,
)
from jiro.codemode.manifest import _identifier  # noqa: PLC2701 - stub guard
from jiro.mcp.protocol import PROTOCOL_VERSION
from jiro.mcp.transport import _validate_stateless_request

PROJECT_ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------- manifest


class TestManifest:
    def test_matches_the_published_mcp_tools(self) -> None:
        manifest = build_manifest()
        expected = [tool["name"] for tool in mcp_tools()]
        assert list(manifest.names) == expected
        assert len(manifest.tools) == len(expected)
        assert manifest.protocol == PROTOCOL_VERSION
        assert manifest.version

    def test_required_parameters_come_from_the_schema(self) -> None:
        manifest = build_manifest()
        search = manifest.tool("search")
        assert search.required()[0].name == "q"
        web_query = manifest.tool("web_query")
        assert [item.name for item in web_query.required()] == ["sql"]

    def test_python_stub_is_importable_and_forwards_every_tool(self) -> None:
        manifest = build_manifest()
        stub = manifest.python_stub()
        compile(stub, "<stub>", "exec")
        for tool in manifest.tools:
            assert f"def {tool.safe_name}(" in stub
            assert f'jiro.call("{tool.name}"' in stub

    def test_javascript_stub_covers_every_tool(self) -> None:
        manifest = build_manifest()
        stub = manifest.javascript_stub()
        for tool in manifest.tools:
            assert f"async function {tool.safe_name}(" in stub
            assert f'jiro.call("{tool.name}"' in stub

    def test_manifest_payload_is_json_serialisable(self) -> None:
        manifest = build_manifest()
        payload = json.loads(manifest.to_json())
        assert payload["tool_count"] == len(manifest.tools)
        assert payload["protocol"] == PROTOCOL_VERSION
        assert payload["tools"][0]["parameters"]

    def test_defaults_and_enum_survive_into_the_stubs(self) -> None:
        manifest = build_manifest([{
            "name": "demo",
            "description": "A demo tool",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "What to ask"},
                    "limit": {"type": "integer", "default": 5},
                    "mode": {"type": "string", "enum": ["fast", "deep"]},
                },
                "required": ["query"],
            },
        }], version="9.9.9")
        tool = manifest.tools[0]
        assert tool.parameters[0].required is True
        assert tool.parameters[1].default == 5
        assert tool.parameters[2].enum == ("fast", "deep")
        python = manifest.python_stub()
        assert "query: str" in python
        assert "limit: int = None" in python
        javascript = manifest.javascript_stub()
        assert "limit = 5" in javascript

    def test_params_that_cannot_be_python_names_are_skipped(self) -> None:
        manifest = build_manifest([{
            "name": "demo",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "from": {"type": "string"},
                    "not-a-name": {"type": "string"},
                    "ok": {"type": "string"},
                },
                "required": ["ok"],
            },
        }])
        python = manifest.python_stub()
        compile(python, "<stub>", "exec")
        assert "ok: str" in python
        assert "not-a-name" not in python
        assert "from:" not in python
        assert _identifier("from") is None
        assert _identifier("ok") == "ok"

    def test_prompt_is_compact(self) -> None:
        manifest = build_manifest()
        prompt = manifest.prompt()
        assert "25 tools" in prompt or f"{len(manifest.tools)} tools" in prompt
        assert len(prompt) < len(manifest.to_json())
        for tool in manifest.tools:
            assert tool.safe_name in prompt


# --------------------------------------------------------------- bridge


class _Transport:
    def __init__(self, response: bytes) -> None:
        self.response = response
        self.calls: List[Tuple[str, Dict[str, Any], Dict[str, str], float, int]] = []

    def __call__(self, url, body, headers, timeout, limit):
        self.calls.append(
            (url, json.loads(body), dict(headers), timeout, limit))
        return self.response


def _envelope(result: Any, *, request_id: int = 0) -> bytes:
    return json.dumps({
        "jsonrpc": "2.0",
        "id": request_id,
        "result": result,
    }).encode("utf-8")


def _text(payload: Any, *, summary: str = "") -> Dict[str, Any]:
    text = json.dumps(payload)
    if summary:
        text = f"{summary}\n\n---\n\n{text}"
    return {"content": [{"type": "text", "text": text}]}


def _bridge(response: bytes, **kwargs: Any) -> Tuple[Bridge, _Transport]:
    transport = _Transport(response)
    policy = kwargs.pop("policy", BridgePolicy())
    bridge = Bridge(policy=policy, transport=transport, **kwargs)
    return bridge, transport


class TestBridge:
    def test_sends_the_stateless_2026_07_28_envelope(self) -> None:
        bridge, transport = _bridge(_envelope(_text({"ok": True})))
        assert bridge.call("search", {"q": "hello"}) == {"ok": True}
        url, body, headers, timeout, limit = transport.calls[0]
        assert url.endswith("/mcp")
        assert body["method"] == "tools/call"
        assert body["params"]["name"] == "search"
        assert body["params"]["arguments"] == {"q": "hello"}
        assert body["params"]["_meta"][
            "io.modelcontextprotocol/protocolVersion"] == PROTOCOL_VERSION
        assert headers["MCP-Protocol-Version"] == PROTOCOL_VERSION
        assert headers["Mcp-Method"] == "tools/call"
        assert headers["Mcp-Name"] == "search"
        assert timeout == BridgePolicy().timeout
        assert limit == BridgePolicy().max_response_bytes + 1

    def test_envelope_passes_the_server_validator(self) -> None:
        bridge, transport = _bridge(_envelope(_text({"ok": True})))
        bridge.call("search", {"q": "hello"})
        _, body, headers, _, _ = transport.calls[0]
        encoder = "utf-8"
        scope = {
            "type": "http",
            "headers": [
                (name.lower().encode(encoder), value.encode(encoder))
                for name, value in headers.items()
            ],
        }
        request = Request(scope)
        assert _validate_stateless_request(request, [body]) is None

    def test_decodes_a_summary_prefix(self) -> None:
        bridge, _ = _bridge(
            _envelope(_text({"facts": [1]}, summary="Facts: 1 | Sources: 1")))
        assert bridge.call("web_query", {"sql": "SELECT facts FROM web"}) == {
            "facts": [1]}

    def test_unknown_tool_is_denied(self) -> None:
        policy = BridgePolicy(allowed_tools=frozenset({"search"}))
        bridge, transport = _bridge(
            _envelope(_text({"ok": True})), policy=policy)
        with pytest.raises(BridgeDenied):
            bridge.call("scrape", {"url": "https://example.com"})
        assert transport.calls == []

    def test_call_budget_is_enforced(self) -> None:
        policy = BridgePolicy(max_calls=1)
        bridge, transport = _bridge(
            _envelope(_text({"ok": True})), policy=policy)
        assert bridge.call("search", {"q": "one"}) == {"ok": True}
        with pytest.raises(BridgeDenied):
            bridge.call("search", {"q": "two"})
        assert len(transport.calls) == 1

    def test_request_size_is_bounded(self) -> None:
        policy = BridgePolicy(max_request_bytes=20)
        bridge, transport = _bridge(
            _envelope(_text({"ok": True})), policy=policy)
        with pytest.raises(BridgeDenied):
            bridge.call("search", {"q": "x" * 200})
        assert transport.calls == []

    def test_response_size_is_bounded(self) -> None:
        policy = BridgePolicy(max_response_bytes=32)
        bridge, _ = _bridge(b"x" * 64, policy=policy)
        with pytest.raises(BridgeDenied):
            bridge.call("search", {"q": "x"})

    def test_json_rpc_error_becomes_a_bridge_error(self) -> None:
        response = json.dumps({
            "jsonrpc": "2.0", "id": 0,
            "error": {"code": -32602, "message": "bad arguments"},
        }).encode("utf-8")
        bridge, _ = _bridge(response)
        with pytest.raises(BridgeError, match="bad arguments"):
            bridge.call("search", {"q": "x"})

    def test_non_json_response_is_rejected(self) -> None:
        bridge, _ = _bridge(b"<html>nope</html>")
        with pytest.raises(BridgeError, match="non-JSON"):
            bridge.call("search", {"q": "x"})

    def test_remote_hosts_are_refused_by_default(self) -> None:
        with pytest.raises(BridgeDenied, match="not loopback"):
            Bridge("http://example.com/mcp", transport=_Transport(b"{}"))
        allowed = Bridge(
            "http://example.com/mcp",
            policy=BridgePolicy(allow_remote=True),
            transport=_Transport(_envelope(_text({"ok": True}))),
        )
        assert allowed.call("search", {"q": "x"}) == {"ok": True}

    def test_non_http_scheme_is_refused(self) -> None:
        with pytest.raises(BridgeDenied, match="http"):
            Bridge("file:///etc/passwd", transport=_Transport(b"{}"))

    def test_api_key_comes_from_the_environment(self, monkeypatch) -> None:
        monkeypatch.setenv("JIRO_API_KEY", "jsk_test")
        bridge, transport = _bridge(_envelope(_text({"ok": True})))
        bridge.call("search", {"q": "x"})
        assert transport.calls[0][2]["X-API-Key"] == "jsk_test"

    def test_explicit_header_wins_over_the_environment(self, monkeypatch) -> None:
        monkeypatch.setenv("JIRO_API_KEY", "jsk_env")
        bridge, transport = _bridge(
            _envelope(_text({"ok": True})),
            headers={"X-API-Key": "jsk_explicit"})
        bridge.call("search", {"q": "x"})
        assert transport.calls[0][2]["X-API-Key"] == "jsk_explicit"

    def test_transport_failure_is_wrapped(self) -> None:
        def broken(*args):
            raise OSError("connection refused")

        bridge = Bridge(transport=broken)
        with pytest.raises(BridgeError, match="connection refused"):
            bridge.call("search", {"q": "x"})

    def test_bridge_summary_tracks_calls(self) -> None:
        bridge, _ = _bridge(_envelope(_text({"ok": True})))
        bridge.call("search", {"q": "x"})
        payload = bridge.to_dict()
        assert payload["calls"] == 1
        assert payload["policy"]["max_calls"] == BridgePolicy().max_calls


# --------------------------------------------------------------- facade


class _Caller:
    def __init__(self, result: Any = None) -> None:
        self.calls: List[Tuple[str, Dict[str, Any]]] = []
        self.result = result

    def call(self, tool: str, arguments: Dict[str, Any]) -> Any:
        self.calls.append((tool, dict(arguments)))
        return self.result if self.result is not None else {"tool": tool}


class TestToolFacade:
    def test_explicit_methods_map_to_tool_arguments(self) -> None:
        caller = _Caller()
        facade = ToolFacade(caller)
        facade.search("hello", engine="bing")
        facade.search(query="alias")
        facade.scrape("https://example.com", format="text")
        facade.web_query("SELECT facts FROM web")
        assert caller.calls == [
            ("search", {"q": "hello", "engine": "bing"}),
            ("search", {"q": "alias"}),
            ("scrape", {"url": "https://example.com", "format": "text"}),
            ("web_query", {"sql": "SELECT facts FROM web"}),
        ]

    def test_search_requires_a_query(self) -> None:
        facade = ToolFacade(_Caller())
        with pytest.raises(BridgeDenied):
            facade.search()

    def test_none_arguments_are_dropped(self) -> None:
        caller = _Caller()
        facade = ToolFacade(caller)
        facade.call("search", q="x", engine=None)
        assert caller.calls == [("search", {"q": "x"})]

    def test_unknown_tools_resolve_dynamically(self) -> None:
        caller = _Caller()
        facade = ToolFacade(caller)
        assert facade.get_context(query="x") == {"tool": "get_context"}
        assert caller.calls == [("get_context", {"query": "x"})]

    def test_dunder_attributes_are_not_tools(self) -> None:
        facade = ToolFacade(_Caller())
        with pytest.raises(AttributeError):
            facade.__wrapped__
        with pytest.raises(AttributeError):
            facade._missing

    def test_dir_lists_the_allowlist(self) -> None:
        policy = BridgePolicy(allowed_tools=frozenset({"search", "web_query"}))
        bridge, _ = _bridge(_envelope(_text({})), policy=policy)
        facade = ToolFacade(bridge)
        assert set(dir(facade)) == {
            "call", "search", "scrape", "web_query"}


# --------------------------------------------------------------- sandbox


class TestSandbox:
    def test_expression_returns_its_value(self) -> None:
        result = run_code("1 + 2", tools=ToolFacade(_Caller()))
        assert result.value == 3
        assert result.steps == 1

    def test_result_variable_is_returned(self) -> None:
        code = "items = [1, 2, 3]\nresult = sum(items)"
        result = run_code(code, tools=ToolFacade(_Caller()))
        assert result.value == 6

    def test_tool_calls_are_recorded(self) -> None:
        facade = ToolFacade(_Caller())
        result = run_code(
            'result = jiro.search("x")\nresult = jiro.web_query("SELECT 1")',
            tools=facade,
        )
        assert result.calls == ("search", "web_query")
        assert result.value == {"tool": "web_query"}

    def test_tool_allowlist_is_enforced(self) -> None:
        facade = ToolFacade(_Caller())
        policy = SandboxPolicy(allowed_tools=("search",))
        with pytest.raises(SandboxViolation, match="not allowed"):
            run_code("result = jiro.scrape('https://x')",
                     tools=facade, policy=policy)

    def test_tools_are_limited_by_default(self) -> None:
        facade = ToolFacade(_Caller())
        with pytest.raises(SandboxViolation, match="not allowed"):
            run_code("result = jiro.delete_everything()", tools=facade)

    def test_print_is_captured_and_truncated(self) -> None:
        result = run_code(
            'print("hello")', tools=ToolFacade(_Caller()),
            policy=SandboxPolicy(max_output_chars=4))
        assert result.stdout == "hell"
        assert result.truncated is True

    def test_json_helper_is_available(self) -> None:
        result = run_code(
            'result = json.loads("{\\"a\\": 1}")',
            tools=ToolFacade(_Caller()))
        assert result.value == {"a": 1}

    def test_value_is_json_safe(self) -> None:
        result = run_code(
            "result = {1: (2, 3)}", tools=ToolFacade(_Caller()))
        assert result.value == {"1": [2, 3]}

    def test_value_is_bounded(self) -> None:
        result = run_code(
            'result = "x" * 100', tools=ToolFacade(_Caller()),
            policy=SandboxPolicy(max_value_chars=10))
        assert len(result.value) <= 10
        assert result.truncated is True

    @pytest.mark.parametrize("code", [
        "import os",
        "from os import system",
        "open('/etc/passwd')",
        "().__class__.__mro__",
        "getattr(1, '__class__')",
        "__builtins__['open']",
        "global x\nx = 1",
    ])
    def test_dangerous_code_is_refused(self, code: str) -> None:
        with pytest.raises(SandboxViolation):
            run_code(code, tools=ToolFacade(_Caller()))

    def test_syntax_errors_are_reported(self) -> None:
        with pytest.raises(SandboxViolation, match="syntax error"):
            validate("def broken(:\n    pass")

    def test_empty_code_is_refused(self) -> None:
        with pytest.raises(SandboxViolation, match="empty"):
            validate("   ")

    def test_step_budget_stops_a_runaway_loop(self) -> None:
        policy = SandboxPolicy(max_steps=2000, max_seconds=0)
        with pytest.raises(SandboxTimeout, match="step budget"):
            run_code("while True:\n    pass", tools=ToolFacade(_Caller()),
                     policy=policy)

    def test_trace_state_is_restored(self) -> None:
        before = sys.gettrace()
        run_code("result = 1", tools=ToolFacade(_Caller()))
        assert sys.gettrace() is before

    def test_output_includes_calls_and_timing(self) -> None:
        result = run_code(
            "result = jiro.search('x')", tools=ToolFacade(_Caller()))
        payload = result.to_dict()
        assert payload["calls"] == ["search"]
        assert payload["elapsed_ms"] >= 0
        json.dumps(payload)


# --------------------------------------------------------------- docs


def test_codemode_doc_is_a_three_step_guide() -> None:
    path = PROJECT_ROOT / "docs" / "codemode.md"
    text = path.read_text(encoding="utf-8")
    assert "Step 1" in text
    assert "Step 2" in text
    assert "Step 3" in text
    for client in ("Claude Code", "OpenCode", "Codex"):
        assert client in text


def test_codemode_package_is_importable_from_the_stub() -> None:
    manifest = build_manifest()
    tree = ast.parse(manifest.python_stub())
    assert any(isinstance(node, ast.FunctionDef) for node in tree.body)
