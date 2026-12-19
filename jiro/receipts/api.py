"""REST surface for Receipts: verified answers, evidence packets and provenance.

Mounted by :mod:`jiro.server`. Identities come from the authenticated key; a
caller can never read another key's packets. When auth is disabled (local
single-user mode) all packets on the instance are visible.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from jiro import __version__
from jiro.auth import AuthContext
from jiro.receipts.service import ReceiptsNotFound, ReceiptsValidationError
from jiro.receipts.util import PACKET_DISCLAIMER
from jiro.server.deps import get_auth_context, record_usage

router = APIRouter(tags=["receipts"])
prov_router = APIRouter(prefix="/provenance", tags=["provenance"])


# ------------------------------------------------------------------ helpers
def _settings(request: Request) -> Any:
    return request.app.state.settings


def _auth_enabled(request: Request) -> bool:
    return bool(getattr(_settings(request), "auth_enabled", False))


def _service(request: Request) -> Any:
    service = getattr(request.app.state, "receipts", None)
    if service is None:
        raise ReceiptsValidationError("receipts service is unavailable")
    return service


def _ledger(request: Request) -> Any:
    ledger = getattr(request.app.state, "provenance_ledger", None)
    if ledger is None:
        raise ReceiptsValidationError("provenance ledger is unavailable")
    return ledger


def _store(request: Request) -> Any:
    store = getattr(request.app.state, "receipts_store", None)
    if store is None:
        raise ReceiptsValidationError("receipts store is unavailable")
    return store


def _owner(ctx: AuthContext) -> Optional[str]:
    return ctx.key_id


def _principal(ctx: AuthContext) -> str:
    return f"key:{ctx.key_id}" if ctx.key_id else "local"


def _safe_filename(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "", value or "") or "receipt"


async def _require_packet_access(request: Request, packet_id: str,
                                 ctx: AuthContext) -> None:
    db = request.app.state.db
    row = await db.fetchone(
        "SELECT owner_key_id FROM evidence_packets WHERE id = ?", (packet_id,))
    if not row:
        raise ReceiptsNotFound(f"packet not found: {packet_id}")
    if _auth_enabled(request) and row.get("owner_key_id") != ctx.key_id:
        # 404 rather than 403 so packet ids cannot be probed across keys.
        raise ReceiptsNotFound(f"packet not found: {packet_id}")


# ------------------------------------------------------------------- models
class AskRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    scope: Optional[str] = Field(default=None, max_length=24)
    max_sources: int = Field(default=5, ge=1, le=20)
    collection_ids: List[str] = Field(default_factory=list)
    provider: Optional[str] = Field(default=None, max_length=64)
    model: Optional[str] = Field(default=None, max_length=128)


class VerifyRequest(BaseModel):
    claim: Optional[str] = Field(default=None, max_length=2000)
    packet_id: Optional[str] = Field(default=None, max_length=80)
    claim_id: Optional[str] = Field(default=None, max_length=80)
    scope: Optional[str] = Field(default=None, max_length=24)
    collection_ids: List[str] = Field(default_factory=list)
    max_sources: int = Field(default=4, ge=1, le=10)
    provider: Optional[str] = Field(default=None, max_length=64)
    model: Optional[str] = Field(default=None, max_length=128)


class VerifyPacketRequest(BaseModel):
    claim_id: Optional[str] = Field(default=None, max_length=80)


# ----------------------------------------------------------------- receipts
@router.post("/ask", summary="Ask a question and get a receipted, verified answer")
async def ask(
    request: Request,
    body: AskRequest,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    """Run web + private retrieval, synthesize, and seal every claim into a packet.

    The response is a ``jiro.receipts/v1`` evidence packet: each claim is
    marked ``verified``, ``partial`` or ``unsupported`` and carries an exact
    quote span into a saved snapshot. When nothing can be grounded the service
    refuses with ``Insufficient evidence`` instead of guessing.
    """
    request.state.auth = ctx
    service = _service(request)
    packet = await service.ask(
        body.query,
        max_sources=body.max_sources,
        scope=body.scope,
        collection_ids=body.collection_ids,
        provider=body.provider,
        model=body.model,
        principal=_principal(ctx),
        owner_key_id=_owner(ctx),
    )
    await record_usage(
        request, endpoint="/ask", status=200,
        latency_ms=float(packet.get("latency_ms") or 0.0),
        engine=packet.get("engine_served") or packet.get("engine_requested") or None,
        query=body.query,
        tokens={"in": 0, "out": len(packet.get("answer") or "") // 4},
    )
    return packet


@router.post("/verify", summary="Verify a claim, or re-verify a stored packet")
async def verify(
    request: Request,
    body: VerifyRequest,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    request.state.auth = ctx
    if body.packet_id:
        await _require_packet_access(request, body.packet_id, ctx)
    service = _service(request)
    started = time.perf_counter()
    result = await service.verify(
        claim=body.claim,
        packet_id=body.packet_id,
        claim_id=body.claim_id,
        scope=body.scope,
        collection_ids=body.collection_ids,
        max_sources=body.max_sources,
        provider=body.provider,
        model=body.model,
        principal=_principal(ctx),
    )
    await record_usage(
        request, endpoint="/verify", status=200,
        latency_ms=(time.perf_counter() - started) * 1000,
        query=body.claim or body.packet_id, engine="verify",
    )
    return result


@router.get("/receipts", summary="List recent evidence packets")
async def list_receipts(
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
    limit: int = Query(default=30, ge=1, le=200),
) -> Dict[str, Any]:
    store = _store(request)
    owner = _owner(ctx) if _auth_enabled(request) else None
    packets = await store.list_packets(limit=limit, owner_key_id=owner)
    return {"count": len(packets), "packets": packets,
            "schema": "jiro.receipts/v1", "version": __version__}


@router.get("/receipts/{packet_id}", summary="Fetch one evidence packet")
async def get_receipt(
    request: Request,
    packet_id: str,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    await _require_packet_access(request, packet_id, ctx)
    packet = await _store(request).get_packet(packet_id)
    if packet is None:
        raise ReceiptsNotFound(f"packet not found: {packet_id}")
    return packet


@router.post("/receipts/{packet_id}/verify",
             summary="Re-verify a stored packet's claims and quote spans")
async def verify_receipt(
    request: Request,
    packet_id: str,
    body: Optional[VerifyPacketRequest] = None,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    request.state.auth = ctx
    await _require_packet_access(request, packet_id, ctx)
    service = _service(request)
    started = time.perf_counter()
    result = await service.verify(
        packet_id=packet_id,
        claim_id=(body.claim_id if body else None),
        principal=_principal(ctx),
    )
    await record_usage(
        request, endpoint="/receipts/verify", status=200,
        latency_ms=(time.perf_counter() - started) * 1000,
        query=packet_id, engine="verify",
    )
    return result


@router.get("/receipts/{packet_id}/bundle",
            summary="Download a single-answer evidence bundle (zip)")
async def receipt_bundle(
    request: Request,
    packet_id: str,
    ctx: AuthContext = Depends(get_auth_context),
) -> Response:
    await _require_packet_access(request, packet_id, ctx)
    data = await _service(request).build_bundle(packet_id)
    filename = f"jiro-evidence-{_safe_filename(packet_id)}.zip"
    return Response(
        content=data, media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# --------------------------------------------------------------- provenance
@prov_router.get("/summary", summary="Provenance and receipts overview")
async def provenance_summary(
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    ledger = _ledger(request)
    store = _store(request)
    settings = _settings(request)
    chain = await ledger.verify_chain()
    collections_count = 0
    coll = getattr(request.app.state, "collections", None)
    if coll is not None:
        try:
            owner = _owner(ctx) if _auth_enabled(request) else None
            collections_count = len(await coll.list_collections(owner_key_id=owner))
        except Exception:
            collections_count = 0
    return {
        "version": __version__,
        "schema": "jiro.receipts/v1",
        "packets": await store.count(),
        "ledger_entries": chain.get("entries", 0),
        "chain": {
            "valid": bool(chain.get("valid")),
            "head": chain.get("head", ""),
            "first_broken_seq": chain.get("first_broken_seq"),
        },
        "collections": collections_count,
        "retention": getattr(ledger, "retention", "indefinite"),
        "receipts_enabled": bool((getattr(settings, "receipts", None) or {}).get("enabled", True)),
        "disclaimer": PACKET_DISCLAIMER,
        "generated_at": time.time(),
    }


@prov_router.get("/ledger", summary="Read the hash-chained retrieval ledger")
async def provenance_ledger(
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
    limit: int = Query(default=100, ge=1, le=1000),
    event_type: Optional[str] = Query(default=None, max_length=64),
    packet_id: Optional[str] = Query(default=None, max_length=80),
) -> Dict[str, Any]:
    ledger = _ledger(request)
    entries = await ledger.list_entries(
        limit=limit, event_type=event_type or None, packet_id=packet_id or None)
    head = await ledger.head()
    return {
        "count": len(entries),
        "total": await ledger.count(),
        "chain_head": (head or {}).get("entry_hash", ""),
        "entries": entries,
        "retention": getattr(ledger, "retention", "indefinite"),
    }


@prov_router.get("/verify", summary="Verify ledger hash chain integrity")
async def provenance_verify(
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    chain = await _ledger(request).verify_chain()
    chain["checked_at"] = time.time()
    return chain


@prov_router.get("/export", summary="Export the ledger as JSONL or a12 projection")
async def provenance_export(
    request: Request,
    fmt: str = Query(default="jsonl", alias="format",
                     description="jsonl | a12"),
    ctx: AuthContext = Depends(get_auth_context),
) -> Response:
    ledger = _ledger(request)
    value = (fmt or "jsonl").strip().lower()
    if value == "jsonl":
        body = await ledger.export_jsonl()
        return Response(
            content=body, media_type="application/x-ndjson",
            headers={"Content-Disposition": 'attachment; filename="jiro-ledger.jsonl"'},
        )
    if value in ("a12", "json"):
        payload = await ledger.export_a12()
        return Response(
            content=json.dumps(payload, ensure_ascii=False, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="jiro-ledger-a12.json"'},
        )
    raise ReceiptsValidationError("format must be 'jsonl' or 'a12'")


@prov_router.get("/audit-pack", summary="Build a verifiable audit pack (zip)")
async def provenance_audit_pack(
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
) -> Response:
    ledger = _ledger(request)
    store = _store(request)
    settings = _settings(request)
    data = await ledger.build_audit_pack(store, version=__version__, settings=settings)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    return Response(
        content=data, media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="jiro-audit-pack-{stamp}.zip"',
        },
    )
