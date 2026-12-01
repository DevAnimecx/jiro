"""REST surface for agent-to-agent delegation.

* ``GET /.well-known/agent-card.json`` - the card a peer reads first
* ``GET /v1/a2a/card`` - the same card under a versioned path
* ``POST /v1/a2a/tasks`` - run a delegated task in a role
* ``GET /v1/a2a/tasks`` - recent delegated-task history

The endpoint uses the same authentication as the rest of the API. When auth is
disabled (the default local setup), a peer on the same host can delegate
directly. When auth is enabled, a peer must present a key like any other client.

The role allowlist is enforced here, not in the caller, so a peer cannot ask
for a tool its advertised role does not include.
"""

from __future__ import annotations

import asyncio
import json
import socket
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from jiro.a2a.delegate import execute_local
from jiro.a2a.protocol import (
    A2AError,
    A2ARoleError,
    AgentCard,
    TaskRequest,
    card_from_settings,
)
from jiro.a2a.roles import load_roles, tools_for
from jiro.auth import AuthContext
from jiro.server.deps import get_auth_context

router = APIRouter(tags=["a2a"])


class TaskBody(BaseModel):
    task: str = Field(..., min_length=1, max_length=4000)
    role: str = Field("researcher", max_length=100)
    payload: Dict[str, Any] = Field(default_factory=dict)
    parent_id: str = Field("", max_length=100)
    requester: str = Field("", max_length=300)
    deadline_ms: int = Field(0, ge=0, le=600_000)


def _settings(request: Request):
    return request.app.state.settings


def _base_url(request: Request) -> str:
    settings = _settings(request)
    configured = settings.get("server.public_url", "") or settings.get(
        "server.base_url", "")
    if configured:
        return str(configured).rstrip("/")
    return str(request.base_url).rstrip("/")


def _instance(request: Request) -> str:
    settings = _settings(request)
    configured = str(settings.get("a2a.instance") or "").strip()
    return configured or socket.gethostname() or "jiro"


def build_card(request: Request) -> AgentCard:
    from jiro import __version__

    roles = load_roles(_settings(request))
    tools = []
    for name in roles:
        for tool in tools_for(name):
            if tool not in tools:
                tools.append(tool)
    return card_from_settings(
        _settings(request),
        url=_base_url(request),
        version=__version__,
        tools=tools,
    )


@router.get("/.well-known/agent-card.json", summary="A2A agent card")
async def well_known_card(request: Request) -> Dict[str, Any]:
    return build_card(request).to_dict()


@router.get("/v1/a2a/card", summary="A2A agent card (versioned path)")
async def versioned_card(request: Request) -> Dict[str, Any]:
    return build_card(request).to_dict()


def _db(request: Request):
    stack = getattr(request.app.state, "memory_stack", None)
    if stack is not None:
        database = getattr(stack, "database", None)
        if database is not None:
            return database
    return getattr(request.app.state, "db", None)


async def _record(request: Request, body: TaskBody, result: Any) -> None:
    db = _db(request)
    if db is None:
        return
    try:
        await db.execute(
            """
            INSERT INTO a2a_tasks
                (id, parent_id, role, task, status, result, provenance, error, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                result.task_id,
                body.parent_id,
                result.role,
                body.task,
                result.status,
                json.dumps(result.result, default=str),
                json.dumps(
                    result.provenance.to_dict() if result.provenance else {},
                    default=str,
                ),
                result.error,
                result.created_at,
            ),
        )
    except Exception:
        # The result already exists; history is best effort and must not turn
        # a successful delegation into a 500.
        return


@router.post("/v1/a2a/tasks", summary="Delegate a task to this instance")
async def create_task(
    body: TaskBody,
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    settings = _settings(request)
    if not settings.get("a2a.enabled", True):
        raise HTTPException(status_code=403, detail="delegation is disabled")
    if body.role not in load_roles(settings):
        raise HTTPException(
            status_code=403,
            detail=f"this instance does not advertise role {body.role!r}",
        )
    server = getattr(request.app.state, "mcp_server", None)
    if server is None:
        raise HTTPException(
            status_code=503, detail="the MCP dispatcher is not available")

    timeout = float(settings.get("a2a.timeout_seconds", 60) or 60)
    if body.deadline_ms:
        timeout = min(timeout, body.deadline_ms / 1000)
    delegated = TaskRequest(
        task=body.task,
        role=body.role,
        payload=body.payload,
        parent_id=body.parent_id,
        requester=body.requester or ctx.bucket,
        deadline_ms=body.deadline_ms,
    )
    try:
        result = await asyncio.wait_for(
            execute_local(
                server,
                delegated,
                instance=_instance(request),
                url=_base_url(request),
            ),
            timeout=timeout,
        )
    except asyncio.TimeoutError as exc:
        raise HTTPException(
            status_code=504, detail=f"task exceeded {timeout:.0f}s") from exc
    except A2ARoleError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except A2AError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _record(request, body, result)
    return result.to_dict()


@router.get("/v1/a2a/tasks", summary="Recent delegated tasks")
async def list_tasks(
    request: Request,
    limit: int = Query(20, ge=1, le=200),
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    db = _db(request)
    if db is None:
        return {"tasks": []}
    rows = await db.fetchall(
        "SELECT * FROM a2a_tasks ORDER BY created_at DESC LIMIT ?", (limit,))
    tasks = []
    for row in rows:
        tasks.append({
            "id": row["id"],
            "parent_id": row["parent_id"],
            "role": row["role"],
            "task": row["task"],
            "status": row["status"],
            "result": json.loads(row["result"] or "null"),
            "provenance": json.loads(row["provenance"] or "{}"),
            "error": row["error"],
            "created_at": row["created_at"],
        })
    return {"tasks": tasks}


__all__ = ["build_card", "router"]
