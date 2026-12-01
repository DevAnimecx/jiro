"""A narrow bridge between sandboxed Code Mode code and a running Jiro server.

The sandbox never gets a socket. It gets a :class:`ToolFacade`; each method on
the facade becomes one JSON-RPC ``tools/call`` to the server's MCP endpoint. The
bridge validates the tool name against an allowlist, caps the number of calls,
caps request and response sizes, and refuses non-loopback hosts by default.

That is the "thin proxy" the Code Mode pattern asks for: the capability lives in
the host process, and the generated code can only ask for it by name.
"""

from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, List, Optional

from jiro.mcp.protocol import PROTOCOL_VERSION

DEFAULT_URL = "http://127.0.0.1:8000/mcp"
DEFAULT_MAX_CALLS = 32
DEFAULT_MAX_REQUEST_BYTES = 128 * 1024
DEFAULT_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
DEFAULT_TIMEOUT = 30.0

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})


class BridgeError(RuntimeError):
    """A bridge call failed. The message is safe to show to the agent."""


class BridgeDenied(BridgeError):
    """The call is outside the policy (tool, host, size or budget)."""


@dataclass(frozen=True)
class BridgePolicy:
    """Hard limits for one sandbox run."""

    allowed_tools: Optional[FrozenSet[str]] = None
    max_calls: int = DEFAULT_MAX_CALLS
    max_request_bytes: int = DEFAULT_MAX_REQUEST_BYTES
    max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES
    timeout: float = DEFAULT_TIMEOUT
    allow_remote: bool = False

    def check_tool(self, name: str) -> None:
        if self.allowed_tools is None:
            return
        if name not in self.allowed_tools:
            raise BridgeDenied(
                f"tool {name!r} is not allowed in this sandbox; "
                f"allowed: {', '.join(sorted(self.allowed_tools)) or 'none'}")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "allowed_tools": (
                sorted(self.allowed_tools)
                if self.allowed_tools is not None else None),
            "max_calls": self.max_calls,
            "max_request_bytes": self.max_request_bytes,
            "max_response_bytes": self.max_response_bytes,
            "timeout": self.timeout,
            "allow_remote": self.allow_remote,
        }


def _validate_url(url: str, *, allow_remote: bool) -> str:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https"):
        raise BridgeDenied("bridge URL must use http or https")
    if not parsed.hostname:
        raise BridgeDenied("bridge URL has no host")
    if not allow_remote and parsed.hostname not in _LOOPBACK_HOSTS:
        raise BridgeDenied(
            f"bridge host {parsed.hostname!r} is not loopback; "
            "set allow_remote=True to opt in")
    return url


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would escape the loopback check, so refuse it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise BridgeDenied("bridge refuses HTTP redirects")


class HttpTransport:
    """POST bytes to the MCP endpoint with urllib. No retries, one timeout."""

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(_NoRedirect())

    def __call__(
        self, url: str, body: bytes, headers: Dict[str, str], timeout: float,
        limit: int,
    ) -> bytes:
        request = urllib.request.Request(
            url, data=body, headers=headers, method="POST")
        with self._opener.open(request, timeout=timeout) as response:
            return response.read(limit)


Transport = Callable[[str, bytes, Dict[str, str], float, int], bytes]


def _decode_tool_result(result: Any) -> Any:
    """Unwrap the MCP text-content envelope into plain Python data."""
    if isinstance(result, dict):
        content = result.get("content")
        if isinstance(content, list):
            texts: List[str] = []
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    text = item.get("text")
                    if isinstance(text, str):
                        texts.append(text)
            if texts:
                return _maybe_json("\n".join(texts))
        if "structuredContent" in result:
            return result["structuredContent"]
    return result


def _maybe_json(text: str) -> Any:
    stripped = text.strip()
    if not stripped:
        return ""
    try:
        return json.loads(stripped)
    except (TypeError, ValueError):
        pass
    # Long tools prepend a short human summary before the JSON body.
    marker = "\n\n---\n\n"
    if marker in text:
        tail = text.split(marker, 1)[1].strip()
        try:
            return json.loads(tail)
        except (TypeError, ValueError):
            pass
    return text


class Bridge:
    """One JSON-RPC call at a time, under a :class:`BridgePolicy`."""

    def __init__(
        self,
        url: str = DEFAULT_URL,
        *,
        api_key: Optional[str] = None,
        policy: Optional[BridgePolicy] = None,
        transport: Optional[Transport] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self.policy = policy or BridgePolicy()
        self.url = _validate_url(url, allow_remote=self.policy.allow_remote)
        self._transport = transport or HttpTransport()
        self._headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
            "User-Agent": "jiro-codemode/1.0",
            **(headers or {}),
        }
        key = api_key or os.environ.get("JIRO_API_KEY", "")
        if key:
            self._headers.setdefault("X-API-Key", key)
        self.calls = 0
        self._next_id = 0

    def call(self, tool: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
        name = str(tool or "").strip()
        if not name:
            raise BridgeDenied("tool name is required")
        self.policy.check_tool(name)
        if self.calls >= self.policy.max_calls:
            raise BridgeDenied(
                f"call budget exhausted ({self.policy.max_calls} calls)")
        payload = {
            "jsonrpc": "2.0",
            "id": self._next_id,
            "method": "tools/call",
            "params": {
                "name": name,
                "arguments": dict(arguments or {}),
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
                },
            },
        }
        body = json.dumps(payload, default=str).encode("utf-8")
        if len(body) > self.policy.max_request_bytes:
            raise BridgeDenied(
                f"request is {len(body)} bytes; limit is "
                f"{self.policy.max_request_bytes}")
        headers = dict(self._headers)
        headers["Mcp-Method"] = "tools/call"
        headers["Mcp-Name"] = name
        self._next_id += 1
        self.calls += 1

        started = time.perf_counter()
        try:
            raw = self._transport(
                self.url, body, headers, self.policy.timeout,
                self.policy.max_response_bytes + 1,
            )
        except BridgeError:
            raise
        except Exception as exc:  # urllib, socket, TLS, DNS
            raise BridgeError(f"bridge request failed: {exc}") from exc
        if len(raw) > self.policy.max_response_bytes:
            raise BridgeDenied(
                f"response exceeds {self.policy.max_response_bytes} bytes")
        try:
            envelope = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise BridgeError(
                f"bridge returned non-JSON after "
                f"{time.perf_counter() - started:.2f}s") from exc
        if not isinstance(envelope, dict):
            raise BridgeError("bridge returned an unexpected envelope")
        error = envelope.get("error")
        if error:
            message = (
                error.get("message") if isinstance(error, dict) else str(error))
            raise BridgeError(f"tool {name!r} failed: {message}")
        if "result" not in envelope:
            raise BridgeError(f"tool {name!r} returned no result")
        return _decode_tool_result(envelope["result"])

    def to_dict(self) -> Dict[str, Any]:
        return {
            "url": self.url,
            "calls": self.calls,
            "policy": self.policy.to_dict(),
        }


class ToolFacade:
    """The object injected into sandboxed code as ``jiro``.

    ``jiro.search(...)``, ``jiro.scrape(...)`` and ``jiro.web_query(...)`` are
    explicit for discoverability; any other allowlisted tool resolves through
    ``__getattr__``.
    """

    def __init__(self, caller: Any) -> None:
        self._caller = caller

    def call(self, tool: str, **arguments: Any) -> Any:
        cleaned = {key: value for key, value in arguments.items()
                   if value is not None}
        return self._caller.call(tool, cleaned)

    def search(
        self, q: str = "", *, query: str = "", **options: Any,
    ) -> Any:
        """Search the web. ``query=`` is accepted as an alias for ``q``."""
        text = q or query
        if not text:
            raise BridgeDenied("search needs a query")
        return self.call("search", q=text, **options)

    def scrape(self, url: str, **options: Any) -> Any:
        return self.call("scrape", url=url, **options)

    def web_query(self, sql: str, **options: Any) -> Any:
        return self.call("web_query", sql=sql, **options)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)

        def tool(**arguments: Any) -> Any:
            return self.call(name, **arguments)

        tool.__name__ = name
        tool.__doc__ = f"Call the {name} MCP tool through the bridge."
        return tool

    def __dir__(self) -> List[str]:
        allowed = getattr(self._caller, "policy", None)
        names = getattr(allowed, "allowed_tools", None)
        return sorted(set(names or ()) | {"call", "search", "scrape", "web_query"})


__all__ = [
    "Bridge",
    "BridgeDenied",
    "BridgeError",
    "BridgePolicy",
    "DEFAULT_MAX_CALLS",
    "DEFAULT_MAX_REQUEST_BYTES",
    "DEFAULT_MAX_RESPONSE_BYTES",
    "DEFAULT_TIMEOUT",
    "DEFAULT_URL",
    "HttpTransport",
    "ToolFacade",
]
