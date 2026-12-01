"""REST surface for the memory layer.

The endpoints are deliberately read-mostly: memory is written by the runtime
(searches, scrapes, tasks) and curated by the dream pass. The write endpoints
that do exist are explicit, auditable actions — remember a fact, record a
snapshot, update a trust score, forget data.

Every endpoint is owner-scoped through the authenticated key. There is no
``owner_key_id`` request parameter: identity comes from the request, so a
caller cannot name someone else's memory.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from jiro.auth import AuthContext
from jiro.memory.errors import MemoryUnavailable, MemoryValidationError
from jiro.memory.procedural import EngineTracker, query_pattern
from jiro.memory.semantic import LLMFactExtractor, extract_facts, ingest_facts
from jiro.memory.temporal import normalise_url, parse_since
from jiro.memory.types import (
    MemoryScope,
    MemoryType,
    Provenance,
    ScopeKind,
    Verification,
)
from jiro.server.deps import get_auth_context

router = APIRouter(prefix="/memory", tags=["memory"])

#: Process-local hit-rate counters. Not durable, and labelled as such: a
#: restart resets them. Durable counts live in the repository.
_USAGE: Dict[str, int] = {"searches": 0, "hits": 0}

_SCOPE_TYPES = {
    "working": (MemoryType.WORKING,),
    "episodic": (MemoryType.EPISODIC,),
    "semantic": (MemoryType.SEMANTIC,),
    "procedural": (MemoryType.PROCEDURAL,),
}


def _stack(request: Request) -> Any:
    stack = getattr(request.app.state, "memory_stack", None)
    if stack is None:
        raise MemoryUnavailable(
            "memory is disabled or failed to initialise",
            details={"hint": "set memory.enabled: true and check the startup log"},
        )
    return stack


def _owner(ctx: AuthContext) -> Optional[str]:
    return ctx.key_id


def _scope(kind: str, scope_id: str, owner: Optional[str]) -> MemoryScope:
    try:
        scope_kind = ScopeKind(kind)
    except ValueError as exc:
        raise MemoryValidationError(
            f"unknown scope '{kind}'",
            details={"allowed": [item.value for item in ScopeKind]},
        ) from exc
    return MemoryScope(
        kind=scope_kind,
        scope_id="" if scope_kind is ScopeKind.GLOBAL else scope_id,
        owner_key_id=owner,
    )


def _types(scope: str) -> tuple:
    if scope in ("", "all"):
        return ()
    if scope not in _SCOPE_TYPES:
        raise MemoryValidationError(
            f"unknown memory scope '{scope}'",
            details={"allowed": ["all", *_SCOPE_TYPES]},
        )
    return _SCOPE_TYPES[scope]


# ---------------------------------------------------------------------- models
class ForgetRequest(BaseModel):
    memory_id: Optional[str] = Field(None, max_length=64)
    source_kind: Optional[str] = Field(None, max_length=64)
    source_id: Optional[str] = Field(None, max_length=500)
    scope: Optional[str] = Field(None, max_length=16)
    scope_id: str = Field("", max_length=128)
    url: Optional[str] = Field(None, max_length=2000)
    all: bool = False
    hard: bool = Field(True, description="Physically erase (EDPB minimisation)")


class FactRequest(BaseModel):
    subject: str = Field(..., min_length=1, max_length=200)
    predicate: str = Field(..., min_length=1, max_length=100)
    object: Any
    source_url: Optional[str] = Field(None, max_length=2000)
    source_id: Optional[str] = Field(None, max_length=500)
    confidence: Optional[float] = Field(None, ge=0.0, le=1.0)
    scope: str = Field("global", max_length=16)
    scope_id: str = Field("", max_length=128)


class ExtractRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=100_000)
    source_url: Optional[str] = Field(None, max_length=2000)
    use_llm: bool = False
    scope: str = Field("global", max_length=16)
    scope_id: str = Field("", max_length=128)
    max_facts: int = Field(10, ge=1, le=50)


class SnapshotRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2000)
    content: str = Field(..., min_length=1, max_length=1_000_000)
    title: str = Field("", max_length=500)
    status_code: Optional[int] = Field(None, ge=100, le=599)


class TrustRequest(BaseModel):
    domain: str = Field(..., min_length=1, max_length=300)
    outcome: str = Field("good", max_length=8)
    verified: bool = False
    weight: float = Field(1.0, ge=0.1, le=5.0)
    accuracy: Optional[float] = Field(None, ge=0.0, le=1.0)
    freshness: Optional[float] = Field(None, ge=0.0, le=1.0)
    consistency: Optional[float] = Field(None, ge=0.0, le=1.0)
    corroboration: Optional[float] = Field(None, ge=0.0, le=1.0)


# ------------------------------------------------------------------- retrieval
@router.get("/search", summary="Search memory by scope and similarity")
async def memory_search(
    request: Request,
    q: str = Query("", max_length=2000),
    scope: str = Query("all", max_length=16),
    limit: int = Query(10, ge=1, le=100),
    mode: str = Query("hybrid", pattern="^(lexical|vector|hybrid)$"),
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    stack = _stack(request)
    owner = _owner(ctx)
    types = _types(scope)
    _USAGE["searches"] += 1

    hits: List[Any] = []
    if mode in ("lexical", "hybrid"):
        hits = await stack.service.retrieve(
            q, owner_key_id=owner, types=types, limit=limit)
    if mode in ("vector", "hybrid") and stack.service.vector_store is not None:
        vector_hits = await stack.service.vector_search(
            q, owner_key_id=owner, types=types, limit=limit)
        if mode == "hybrid" and hits:
            merged: Dict[str, Any] = {hit.record.id: hit for hit in hits}
            for hit in vector_hits:
                existing = merged.get(hit.record.id)
                if existing is None or hit.score > existing.score:
                    merged[hit.record.id] = hit
            hits = sorted(merged.values(), key=lambda item: -item.score)[:limit]
        else:
            hits = vector_hits

    if hits:
        _USAGE["hits"] += 1
    return {
        "query": q,
        "scope": scope,
        "mode": mode,
        "count": len(hits),
        "hits": [hit.to_dict() for hit in hits],
    }


@router.get("/timeline", summary="Every recorded version of a URL")
async def memory_timeline(
    request: Request,
    url: str = Query(..., max_length=2000),
    last: str = Query("30d", max_length=32),
    limit: int = Query(50, ge=1, le=500),
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    stack = _stack(request)
    since = parse_since(last)
    snapshots = await stack.temporal.timeline(
        url, owner_key_id=_owner(ctx), since=since, limit=limit)
    return {
        "url": normalise_url(url),
        "since": last,
        "count": len(snapshots),
        "snapshots": [snapshot.to_dict() for snapshot in snapshots],
    }


@router.get("/diff", summary="What changed for a URL since a date")
async def memory_diff(
    request: Request,
    url: str = Query(..., max_length=2000),
    since: str = Query("30d", max_length=32),
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    stack = _stack(request)
    diff = await stack.temporal.diff(
        url, since=since, owner_key_id=_owner(ctx))
    return diff.to_dict()


@router.get("/trust", summary="Domain trust score and its evidence")
async def memory_trust(
    request: Request,
    domain: Optional[str] = Query(None, max_length=300),
    limit: int = Query(20, ge=1, le=200),
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    stack = _stack(request)
    owner = _owner(ctx)
    if domain:
        return (await stack.trust.get(domain, owner_key_id=owner)).to_dict()
    return {
        "prior": stack.trust.prior,
        "distribution": await stack.trust.distribution(owner_key_id=owner),
        "domains": [
            score.to_dict()
            for score in await stack.trust.top(
                owner_key_id=owner, limit=limit)
        ],
    }


@router.post("/trust", summary="Record a verified domain interaction")
async def memory_trust_record(
    request: Request,
    body: TrustRequest,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    stack = _stack(request)
    score = await stack.trust.record(
        body.domain,
        owner_key_id=_owner(ctx),
        outcome=body.outcome,
        verified=body.verified,
        weight=body.weight,
        accuracy=body.accuracy,
        freshness=body.freshness,
        consistency=body.consistency,
        corroboration=body.corroboration,
    )
    return score.to_dict()


@router.get("/stats", summary="Memory counts, trust distribution and hit rate")
async def memory_stats(
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    stack = _stack(request)
    owner = _owner(ctx)
    counts = await stack.service.repo.store_stats(owner_key_id=owner)
    searches = _USAGE["searches"]
    return {
        "memories": counts,
        "retrieval": {
            "searches_since_start": searches,
            "with_hits_since_start": _USAGE["hits"],
            "hit_rate_since_start": (
                round(_USAGE["hits"] / searches, 4) if searches else None),
            "note": "process-local counters; durable counts are under memories",
        },
        "trust": {
            "distribution": await stack.trust.distribution(owner_key_id=owner),
            "top": [score.to_dict() for score in await stack.trust.top(
                owner_key_id=owner, limit=10)],
        },
        "temporal": {
            "snapshots": await stack.temporal.count(owner_key_id=owner),
            "urls": await stack.temporal.urls(owner_key_id=owner, limit=10),
        },
        "engines": [
            stat.to_dict()
            for stat in await stack.engines.stats(
                owner_key_id=owner, limit=10)
        ],
        "embedding": stack.service.stats()["embedding"],
        "vector_store": stack.service.stats()["vector_store"],
    }


# ---------------------------------------------------------------------- writes
@router.post("/facts", summary="Remember one auditable fact")
async def memory_fact(
    request: Request,
    body: FactRequest,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    stack = _stack(request)
    owner = _owner(ctx)
    scope = _scope(body.scope, body.scope_id, owner)
    provenance = (Provenance(
        source_kind="user",
        source_id=body.source_id or body.source_url or (owner or "user"),
        source_url=body.source_url,
        method="user_provided",
    ),)
    record, contradictions = await stack.service.record_fact(
        body.subject, body.predicate, body.object,
        scope=scope,
        confidence=body.confidence,
        verification=Verification.USER_PROVIDED,
        provenance=provenance,
        tags=("api",),
    )
    return {
        "memory": record.to_dict(),
        "contradictions": [item.to_dict() for item in contradictions],
    }


@router.post("/extract", summary="Extract facts from text (offline or LLM)")
async def memory_extract(
    request: Request,
    body: ExtractRequest,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    stack = _stack(request)
    owner = _owner(ctx)
    scope = _scope(body.scope, body.scope_id, owner)
    if body.use_llm:
        llm = getattr(request.app.state, "llm", None)
        facts = await LLMFactExtractor(llm).extract(
            body.text, source_url=body.source_url or "",
            max_facts=body.max_facts)
        extractor = "llm" if getattr(llm, "available", False) else "deterministic"
    else:
        facts = extract_facts(body.text, max_facts=body.max_facts)
        extractor = "deterministic"
    results = await ingest_facts(
        stack.service, facts, scope=scope,
        source_url=body.source_url or "",
        source_kind="url" if body.source_url else "text",
        source_id=body.source_url or None,
    )
    return {
        "extractor": extractor,
        "found": len(facts),
        "stored": sum(1 for item in results if item.get("stored")),
        "facts": results,
    }


@router.post("/snapshots", summary="Record a URL snapshot for temporal diffing")
async def memory_snapshot(
    request: Request,
    body: SnapshotRequest,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    stack = _stack(request)
    snapshot, created = await stack.temporal.record(
        body.url, body.content, owner_key_id=_owner(ctx),
        title=body.title, status_code=body.status_code)
    payload = snapshot.to_dict()
    payload["created"] = created
    return payload


@router.post("/dream", summary="Run the offline consolidation pass")
async def memory_dream(
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    stack = _stack(request)
    report = await stack.dreamer.run(owner_key_id=_owner(ctx))
    return report.to_dict()


@router.post("/forget", summary="Erase memory (data minimisation)")
async def memory_forget(
    request: Request,
    body: ForgetRequest,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    stack = _stack(request)
    owner = _owner(ctx)
    selectors = {
        "memory_id": body.memory_id,
        "source": (body.source_kind, body.source_id),
        "scope": body.scope,
        "url": body.url,
        "all": body.all,
    }
    if not any((body.memory_id, body.source_kind, body.scope, body.url, body.all)):
        raise MemoryValidationError(
            "forget requires at least one selector",
            details={"selectors": list(selectors)},
        )
    if body.source_kind and not body.source_id:
        raise MemoryValidationError(
            "source_kind requires source_id")

    removed: Dict[str, int] = {}
    verification: Dict[str, Any] = {}

    if body.memory_id:
        result = await stack.service.delete(
            body.memory_id, owner_key_id=owner, hard=body.hard)
        removed["memories"] = 1 if result.get("deleted") else 0
        verification["memory"] = result.get("verification", {})
    if body.source_kind and body.source_id:
        result = await stack.service.delete_source(
            source_kind=body.source_kind, source_id=body.source_id,
            owner_key_id=owner, hard=body.hard)
        removed["derived_memories"] = int(result.get("derived_removed", 0))
    if body.scope:
        scope = _scope(body.scope, body.scope_id, owner)
        removed["scoped_memories"] = await stack.service.purge_scope(
            owner_key_id=owner, scope=scope)
    if body.url:
        removed["snapshots"] = await stack.temporal.forget(
            owner_key_id=owner, url=body.url)
        result = await stack.service.delete_source(
            source_kind="url", source_id=normalise_url(body.url),
            owner_key_id=owner, hard=body.hard)
        removed["url_memories"] = int(result.get("derived_removed", 0))
    if body.all:
        removed["all_memories"] = await stack.service.purge_owner(
            owner_key_id=owner)
        removed["trust_domains"] = await stack.trust.forget(owner_key_id=owner)
        removed["all_snapshots"] = await stack.temporal.forget(owner_key_id=owner)
        removed["engine_rows"] = await stack.engines.forget(owner_key_id=owner)

    remaining = await stack.service.repo.store_stats(owner_key_id=owner)
    verification["remaining"] = remaining
    verification["physical_erasure"] = bool(body.hard)
    return {
        "removed": removed,
        "verification": verification,
        "selectors": selectors,
    }


@router.get("/engines", summary="Engine recommendations by query pattern")
async def memory_engines(
    request: Request,
    q: str = Query("", max_length=2000),
    pattern: Optional[str] = Query(None, max_length=200),
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    stack = _stack(request)
    owner = _owner(ctx)
    bucket = pattern or query_pattern(q)
    tracker: EngineTracker = stack.engines
    recommendation = await tracker.recommend(bucket, owner_key_id=owner)
    return {
        "pattern": bucket,
        "recommendation": recommendation.to_dict() if recommendation else None,
        "stats": [
            stat.to_dict()
            for stat in await tracker.stats(
                bucket, owner_key_id=owner, limit=20)
        ],
    }


__all__ = ["router"]
