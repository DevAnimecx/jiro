"""REST surface for persistent research threads.

Identity always comes from the authenticated key; there is no ``owner_key_id``
parameter, so a caller cannot read or steer someone else's thread. The router is
mounted by :mod:`jiro.server` and is inert when threads are disabled.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from jiro.auth import AuthContext
from jiro.server.deps import get_auth_context
from jiro.threads.errors import ThreadUnavailable, ThreadValidationError
from jiro.threads.types import ThreadState

router = APIRouter(prefix="/threads", tags=["threads"])


class ThreadCreate(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    token_budget: Optional[int] = Field(default=None, ge=1000, le=1_000_000)
    request: Dict[str, Any] = Field(default_factory=dict)
    start: bool = True


class ThreadSteer(BaseModel):
    instruction: str = Field(min_length=1, max_length=8000)
    action: Optional[str] = Field(default=None, max_length=32)


def _manager(request: Request) -> Any:
    manager = getattr(request.app.state, "threads", None)
    if manager is None:
        raise ThreadUnavailable(
            "research threads are disabled or failed to initialise",
            details={"hint": "set threads.enabled: true and check the startup log"},
        )
    return manager


def _owner(ctx: AuthContext) -> Optional[str]:
    return ctx.key_id


@router.post("", summary="Create a persistent research thread")
async def create_thread(
    request: Request,
    body: ThreadCreate,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    manager = _manager(request)
    record = await manager.create(
        body.question, owner_key_id=_owner(ctx),
        request=body.request, token_budget=body.token_budget,
        start=body.start,
    )
    return await manager.status(record.id, owner_key_id=_owner(ctx))


@router.get("", summary="List research threads")
async def list_threads(
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
    state: str = Query(default="all"),
    limit: int = Query(default=50, ge=1, le=200),
) -> Dict[str, Any]:
    manager = _manager(request)
    states: List[ThreadState] = []
    if state not in ("all", ""):
        try:
            states = [ThreadState(state)]
        except ValueError as exc:
            raise ThreadValidationError(
                f"unknown thread state '{state}'",
                details={"allowed": [item.value for item in ThreadState]},
            ) from exc
    records = await manager.list(
        owner_key_id=_owner(ctx), states=states, limit=limit)
    return {
        "count": len(records),
        "threads": [
            record.to_status() for record in records
        ],
    }


@router.get("/{thread_id}", summary="Thread status")
async def get_thread(
    request: Request,
    thread_id: str,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    return await _manager(request).status(
        thread_id, owner_key_id=_owner(ctx))


@router.get("/{thread_id}/result", summary="Thread answer")
async def get_thread_result(
    request: Request,
    thread_id: str,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    return await _manager(request).result(
        thread_id, owner_key_id=_owner(ctx))


@router.post("/{thread_id}/steer", summary="Steer a running thread")
async def steer_thread(
    request: Request,
    thread_id: str,
    body: ThreadSteer,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    return await _manager(request).steer(
        thread_id, body.instruction,
        owner_key_id=_owner(ctx), action=body.action)


@router.post("/{thread_id}/pause", summary="Pause a thread, keeping its work")
async def pause_thread(
    request: Request,
    thread_id: str,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    manager = _manager(request)
    await manager.pause(thread_id, owner_key_id=_owner(ctx))
    return await manager.status(thread_id, owner_key_id=_owner(ctx))


@router.post("/{thread_id}/resume", summary="Resume a paused thread")
async def resume_thread(
    request: Request,
    thread_id: str,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    manager = _manager(request)
    await manager.resume(thread_id, owner_key_id=_owner(ctx))
    return await manager.status(thread_id, owner_key_id=_owner(ctx))


@router.post("/{thread_id}/cancel", summary="Cancel a thread permanently")
async def cancel_thread(
    request: Request,
    thread_id: str,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    manager = _manager(request)
    await manager.cancel(thread_id, owner_key_id=_owner(ctx))
    return await manager.status(thread_id, owner_key_id=_owner(ctx))


__all__ = ["router"]
