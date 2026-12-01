"""Delegate a task to another Jiro instance, and run delegated work locally.

The wire is plain JSON over HTTP: ``POST /v1/a2a/tasks``. A task names a role
and either a tool plus arguments or a natural-language query. The receiving
instance enforces the role allowlist itself, runs the tool through its own MCP
dispatcher (the same code path as a direct tool call), and returns the result
with provenance.

Delegation is depth-limited. A peer result may be handed back to the caller,
but it is not re-delegated automatically, so two instances cannot ping-pong a
task forever.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple

import httpx

from .discovery import normalise_url
from .protocol import (
    A2AError,
    A2AValidationError,
    TASKS_PATH,
    Provenance,
    TaskRequest,
    TaskResult,
    new_id,
)
from .roles import check_tool, normalise_role, tools_for

MAX_DEPTH = 2


def unwrap_tool_result(result: Any) -> Any:
    """Turn an MCP tool result into plain data.

    MCP wraps everything in ``content: [{type: "text", text: ...}]``; some
    tools also send ``structuredContent``. Code Mode and A2A both need the
    payload, not the envelope.
    """
    if not isinstance(result, Mapping):
        return result
    structured = result.get("structuredContent")
    if structured is not None:
        return structured
    content = result.get("content")
    if isinstance(content, list):
        texts: List[str] = []
        for item in content:
            if isinstance(item, Mapping) and item.get("type") == "text":
                text = item.get("text")
                if isinstance(text, str):
                    texts.append(text)
        joined = "\n".join(texts).strip()
        if not joined:
            return ""
        try:
            return json.loads(joined)
        except (TypeError, ValueError):
            pass
        marker = "\n\n---\n\n"
        if marker in joined:
            try:
                return json.loads(joined.split(marker, 1)[1].strip())
            except (TypeError, ValueError):
                pass
        return joined
    return result


def _walk(value: Any, depth: int = 0) -> Any:
    if depth > 8:
        return
    yield value
    if isinstance(value, Mapping):
        for item in value.values():
            yield from _walk(item, depth + 1)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _walk(item, depth + 1)


def extract_sources(result: Any, *, limit: int = 100) -> Tuple[str, ...]:
    urls: List[str] = []
    for node in _walk(result):
        if not isinstance(node, Mapping):
            continue
        for key in ("link", "url", "source_url", "href", "source"):
            candidate = node.get(key)
            if isinstance(candidate, str) and candidate.startswith(
                ("http://", "https://")
            ):
                if candidate not in urls:
                    urls.append(candidate)
        if len(urls) >= limit:
            break
    return tuple(urls[:limit])


def extract_engines(result: Any, *, limit: int = 20) -> Tuple[str, ...]:
    engines: List[str] = []
    for node in _walk(result):
        if not isinstance(node, Mapping):
            continue
        for key in ("engine", "engines", "search_engine"):
            value = node.get(key)
            if isinstance(value, str) and value and value not in engines:
                engines.append(value)
            elif isinstance(value, (list, tuple)):
                for item in value:
                    text = str(item)
                    if text and text not in engines:
                        engines.append(text)
        if len(engines) >= limit:
            break
    return tuple(engines[:limit])


def extract_trust(result: Any) -> Dict[str, float]:
    for node in _walk(result):
        if isinstance(node, Mapping) and isinstance(node.get("trust"), Mapping):
            scores: Dict[str, float] = {}
            for domain, value in list(node["trust"].items())[:100]:
                try:
                    scores[str(domain)] = float(value)
                except (TypeError, ValueError):
                    continue
            if scores:
                return scores
    return {}


def choose_tool(request: TaskRequest) -> Tuple[str, Dict[str, Any]]:
    """Pick a tool inside the role allowlist and build its arguments."""
    role = normalise_role(request.role)
    allowed = tools_for(role)
    payload = request.payload
    explicit = str(payload.get("tool") or "").strip()
    if explicit:
        check_tool(role, explicit)
        arguments = payload.get("arguments")
        if arguments is not None and not isinstance(arguments, Mapping):
            raise A2AValidationError("payload.arguments must be an object")
        return explicit, dict(arguments or {})

    sql = str(payload.get("sql") or "").strip()
    if sql:
        check_tool(role, "web_query")
        return "web_query", {"sql": sql}

    url = str(payload.get("url") or "").strip()
    if url and "scrape" in allowed:
        return "scrape", {"url": url}

    if role == "social":
        return "social_search", {
            "query": str(payload.get("query") or request.task),
            **({"platforms": payload["platforms"]} if payload.get("platforms") else {}),
            **({"limit": payload["limit"]} if payload.get("limit") else {}),
        }

    if role == "monitoring":
        return "health_check", {}

    if "search" in allowed:
        arguments = {"q": str(payload.get("query") or request.task)}
        for key in ("num", "engine", "type", "location", "language"):
            if payload.get(key) is not None:
                arguments[key] = payload[key]
        return "search", arguments

    raise A2AError(f"role {role!r} has no default tool")


async def execute_local(
    server: Any,
    request: TaskRequest,
    *,
    instance: str,
    url: str,
    depth: int = 0,
) -> TaskResult:
    """Run ``request`` on this instance through the MCP dispatcher."""
    started = time.perf_counter()
    role = normalise_role(request.role)
    if depth > MAX_DEPTH:
        raise A2AError(f"delegation depth exceeds {MAX_DEPTH}")
    tool, arguments = choose_tool(request)
    if not hasattr(server, "dispatch"):
        raise A2AError("this instance cannot execute delegated tasks")
    message = {
        "jsonrpc": "2.0",
        "id": new_id("rpc"),
        "method": "tools/call",
        "params": {"name": tool, "arguments": arguments},
    }
    envelope = await server.dispatch(message)
    if not isinstance(envelope, Mapping):
        raise A2AError(f"tool {tool!r} returned no envelope")
    error = envelope.get("error")
    if error:
        message = error.get("message") if isinstance(error, Mapping) else str(error)
        return TaskResult(
            task_id=new_id(),
            status="error",
            role=role,
            error=f"{tool}: {message}",
            provenance=Provenance(
                instance=instance,
                url=url,
                role=role,
                tools=(tool,),
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            ),
        )
    result = unwrap_tool_result(envelope.get("result"))
    elapsed = int((time.perf_counter() - started) * 1000)
    return TaskResult(
        task_id=new_id(),
        status="ok",
        role=role,
        result=result,
        provenance=Provenance(
            instance=instance,
            url=url,
            role=role,
            tools=(tool,),
            engines=extract_engines(result),
            sources=extract_sources(result),
            trust=extract_trust(result),
            elapsed_ms=elapsed,
        ),
    )


class A2AClient:
    """A thin client for one or more peers."""

    def __init__(
        self,
        *,
        client: Optional[httpx.AsyncClient] = None,
        timeout: float = 15.0,
    ) -> None:
        self._client = client
        self.timeout = timeout

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        if self._client is not None:
            return await self._client.request(method, url, **kwargs)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            return await client.request(method, url, **kwargs)

    async def card(self, url: str) -> Dict[str, Any]:
        from .protocol import AgentCard

        base = normalise_url(url)
        response = await self._request(
            "GET", base + "/.well-known/agent-card.json")
        if response.status_code != 200:
            response = await self._request("GET", base + "/v1/a2a/card")
        if response.status_code != 200:
            raise A2AError(
                f"{base} returned {response.status_code} for its agent card")
        return AgentCard.from_dict(response.json()).to_dict()

    async def delegate(self, url: str, request: TaskRequest) -> TaskResult:
        base = normalise_url(url)
        response = await self._request(
            "POST", base + TASKS_PATH, json=request.to_dict())
        if response.status_code != 200:
            raise A2AError(
                f"{base} returned {response.status_code}: {response.text[:300]}")
        try:
            result = TaskResult.from_dict(response.json())
        except (ValueError, A2AValidationError) as exc:
            raise A2AError(f"{base} returned an invalid result: {exc}") from exc
        if result.provenance is None:
            raise A2AValidationError(
                f"{base} returned a result without provenance")
        if normalise_url(result.provenance.url) != base:
            raise A2AValidationError(
                f"{base} claimed provenance from {result.provenance.url}")
        return result

    async def search(
        self, url: str, query: str, *, role: str = "researcher", **payload: Any,
    ) -> TaskResult:
        return await self.delegate(url, TaskRequest(
            task=query,
            role=role,
            payload={"query": query, **payload},
            requester="jiro-client",
        ))


async def delegate_task(
    url: str,
    task: str,
    *,
    role: str = "researcher",
    payload: Optional[Dict[str, Any]] = None,
    client: Optional[httpx.AsyncClient] = None,
) -> TaskResult:
    return await A2AClient(client=client).delegate(url, TaskRequest(
        task=task,
        role=role,
        payload=dict(payload or {}),
    ))


__all__ = [
    "A2AClient",
    "MAX_DEPTH",
    "choose_tool",
    "delegate_task",
    "execute_local",
    "extract_engines",
    "extract_sources",
    "extract_trust",
    "unwrap_tool_result",
]
