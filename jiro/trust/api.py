"""REST surface for the trust graph.

Three read paths and one write path:

* ``GET /trust?domain=example.com`` - posterior, components and graph edges
* ``GET /trust/report`` - ranked domains with 95% intervals
* ``POST /trust/override`` - pin a domain to a manual score
* ``DELETE /trust/override`` - remove the pin and read the posterior again

Identity comes from the authenticated key, exactly like the memory API. There
is no owner parameter, so a caller cannot name someone else's graph.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from jiro.auth import AuthContext
from jiro.memory.errors import MemoryValidationError
from jiro.server.deps import get_auth_context
from jiro.trust.graph import TrustEngine

router = APIRouter(prefix="/trust", tags=["trust"])


class OverrideRequest(BaseModel):
    domain: str = Field(..., min_length=1, max_length=300)
    score: float = Field(..., ge=0.0, le=1.0)
    reason: str = Field("", max_length=500)


def _owner(ctx: AuthContext) -> Optional[str]:
    return getattr(ctx, "key_id", None)


def _engine(request: Request) -> TrustEngine:
    stack = getattr(request.app.state, "memory_stack", None)
    if stack is not None:
        db = getattr(stack, "database", None) or getattr(
            request.app.state, "db", None)
        if db is not None:
            return TrustEngine(db, store=stack.trust)
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise HTTPException(
            status_code=503, detail="trust storage is not available")
    return TrustEngine(db)


@router.get("", summary="Domain trust score and graph edges")
async def trust_domain(
    request: Request,
    domain: Optional[str] = Query(None, max_length=300),
    limit: int = Query(20, ge=1, le=200),
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    engine = _engine(request)
    owner = _owner(ctx)
    if domain:
        try:
            node = await engine.graph.node(
                domain, owner_key_id=owner, store=engine.store, limit=limit)
        except MemoryValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        trust = node.pop("trust", {})
        return {**trust, **node}
    return {
        "prior": engine.store.prior,
        "distribution": await engine.store.distribution(owner_key_id=owner),
        "domains": [
            score.to_dict()
            for score in await engine.store.top(
                owner_key_id=owner, limit=limit)
        ],
        "graph": await engine.graph.stats(owner_key_id=owner),
    }


@router.get("/report", summary="Ranked domains with confidence intervals")
async def trust_report(
    request: Request,
    limit: int = Query(10, ge=1, le=100),
    days: int = Query(30, ge=0, le=3650),
    min_interactions: int = Query(1, ge=1, le=100),
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    engine = _engine(request)
    report = await engine.report(
        owner_key_id=_owner(ctx),
        limit=limit,
        days=days,
        min_interactions=min_interactions,
    )
    return report.to_dict()


@router.post("/override", summary="Pin a domain to a manual score")
async def trust_override(
    request: Request,
    body: OverrideRequest,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    engine = _engine(request)
    try:
        score = await engine.override(
            body.domain,
            body.score,
            reason=body.reason,
            owner_key_id=_owner(ctx),
        )
    except MemoryValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        **score.to_dict(),
        "override": {
            "domain": score.domain,
            "score": round(score.score, 4),
            "reason": body.reason,
        },
    }


@router.delete("/override", summary="Clear a manual trust override")
async def trust_override_clear(
    request: Request,
    domain: str = Query(..., min_length=1, max_length=300),
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    engine = _engine(request)
    try:
        removed = await engine.clear_override(
            domain, owner_key_id=_owner(ctx))
        score = await engine.get(domain, owner_key_id=_owner(ctx))
    except MemoryValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"removed": removed, **score.to_dict()}


@router.get("/graph", summary="Corroboration edges for a domain")
async def trust_graph(
    request: Request,
    domain: str = Query(..., min_length=1, max_length=300),
    kind: Optional[str] = Query(None, pattern="^(corroborates|contradicts)$"),
    limit: int = Query(50, ge=1, le=200),
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    engine = _engine(request)
    try:
        node = await engine.graph.node(
            domain,
            owner_key_id=_owner(ctx),
            store=engine.store,
            limit=limit,
        )
        if kind is not None:
            node["edges"] = [
                edge for edge in node["edges"] if edge["kind"] == kind]
            node["corroborators" if kind == "corroborates" else "contradictors"] = [
                edge["target"] if edge["source"] == node["domain"]
                else edge["source"]
                for edge in node["edges"]
            ]
        trust = node.pop("trust", {})
        return {**trust, **node}
    except MemoryValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


__all__ = ["router"]
