"""REST surface for private Collections (0.6.3).

Collections ingest operator-readable text, files under registered roots, and
URLs fetched through the shared SSRF/robots-protected scraping client. Search
is SQLite FTS5 with BM25 ranking. Every ingest and search is recorded in the
provenance ledger.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from jiro.auth import AuthContext
from jiro.collections.service import (
    CollectionNotFound,
    CollectionValidationError,
)
from jiro.server.deps import get_auth_context, record_usage

router = APIRouter(prefix="/collections", tags=["collections"])


# ------------------------------------------------------------------ helpers
def _settings(request: Request) -> Any:
    return request.app.state.settings


def _auth_enabled(request: Request) -> bool:
    return bool(getattr(_settings(request), "auth_enabled", False))


def _service(request: Request) -> Any:
    service = getattr(request.app.state, "collections", None)
    if service is None:
        raise CollectionValidationError("collections service is unavailable")
    return service


def _ledger(request: Request) -> Any:
    return getattr(request.app.state, "provenance_ledger", None)


def _principal(ctx: AuthContext) -> str:
    return f"key:{ctx.key_id}" if ctx.key_id else "local"


async def _collection(request: Request, collection_id: str,
                      ctx: AuthContext) -> Dict[str, Any]:
    coll = await _service(request).get_collection(collection_id)
    if _auth_enabled(request) and coll.get("owner_key_id") != ctx.key_id:
        raise CollectionNotFound(f"collection not found: {collection_id}")
    return coll


def _accessible_owner(request: Request, ctx: AuthContext) -> Optional[str]:
    return ctx.key_id if _auth_enabled(request) else None


async def _append_ingest(request: Request, ctx: AuthContext, coll: Dict[str, Any],
                         doc: Dict[str, Any], status: str) -> None:
    ledger = _ledger(request)
    if ledger is None:
        return
    await ledger.append(
        event_type="collection_ingest",
        principal=_principal(ctx),
        query="",
        scope="collection",
        engine_requested="collection",
        engine_served=str(doc.get("source_type") or "document"),
        collection_ids=[coll["id"]],
        document_ids=[doc.get("id", "")],
        urls=[str(doc.get("uri") or "")] if doc.get("uri") else [],
        snapshot_hashes=[str(doc.get("content_sha256") or "")]
        if doc.get("content_sha256") else [],
        details={
            "status": status,
            "source_type": doc.get("source_type"),
            "collection": coll.get("name", ""),
            "title": doc.get("title", ""),
        },
    )


# ------------------------------------------------------------------- models
class CollectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)


class DocumentIngest(BaseModel):
    text: Optional[str] = Field(default=None, max_length=2_000_000)
    path: Optional[str] = Field(default=None, max_length=2000)
    url: Optional[str] = Field(default=None, max_length=2000)
    title: str = Field(default="", max_length=300)
    uri: Optional[str] = Field(default=None, max_length=1000)


class CollectionSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    collection_ids: List[str] = Field(default_factory=list)
    limit: int = Field(default=10, ge=1, le=50)


# -------------------------------------------------------------------- roots
@router.get("/roots", summary="List operator-registered collection roots")
async def list_roots(
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    return {"roots": _service(request).roots()}


# -------------------------------------------------------------- collections
@router.get("", summary="List private collections")
async def list_collections(
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    collections = await _service(request).list_collections(
        owner_key_id=_accessible_owner(request, ctx))
    return {"count": len(collections), "collections": collections}


@router.post("", summary="Create a private collection")
async def create_collection(
    request: Request,
    body: CollectionCreate,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    request.state.auth = ctx
    coll = await _service(request).create_collection(
        body.name, description=body.description, owner_key_id=ctx.key_id)
    await record_usage(request, endpoint="/collections", status=201,
                       query=body.name, engine="collection")
    return coll


@router.post("/search", summary="Search private collections (SQLite FTS5 / BM25)")
async def search_collections(
    request: Request,
    body: CollectionSearchRequest,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    request.state.auth = ctx
    service = _service(request)
    started = time.perf_counter()
    accessible = await service.list_collections(
        owner_key_id=_accessible_owner(request, ctx))
    allowed = {item["id"] for item in accessible}
    if body.collection_ids:
        ids: List[str] = []
        for cid in body.collection_ids:
            if cid not in allowed:
                raise CollectionNotFound(f"collection not found: {cid}")
            if cid not in ids:
                ids.append(cid)
    else:
        ids = [item["id"] for item in accessible]
    if not ids:
        return {"query": body.query, "count": 0, "results": [],
                "collections_searched": 0, "latency_ms": 0.0}
    hits = await service.search(
        body.query, collection_ids=ids, limit=body.limit)
    latency_ms = round((time.perf_counter() - started) * 1000, 2)
    ledger = _ledger(request)
    entry = None
    if ledger is not None:
        entry = await ledger.append(
            event_type="collection_search",
            principal=_principal(ctx),
            query=body.query,
            scope="collection",
            engine_requested="collection",
            engine_served="sqlite-fts5",
            collection_ids=ids,
            document_ids=[h.get("document_id", "") for h in hits],
            urls=[h.get("uri", "") for h in hits if h.get("uri")],
            snapshot_hashes=[h.get("content_sha256", "") for h in hits
                             if h.get("content_sha256")],
            details={"status": "ok", "hits": len(hits)},
        )
    await record_usage(request, endpoint="/collections/search", status=200,
                       latency_ms=latency_ms, engine="sqlite-fts5",
                       query=body.query)
    return {
        "query": body.query,
        "count": len(hits),
        "results": hits,
        "collections_searched": len(ids),
        "latency_ms": latency_ms,
        "ledger_seq": entry["seq"] if entry else None,
    }


@router.get("/{collection_id}", summary="Collection details")
async def get_collection(
    request: Request,
    collection_id: str,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    return await _collection(request, collection_id, ctx)


@router.delete("/{collection_id}", summary="Delete a collection and its index")
async def delete_collection(
    request: Request,
    collection_id: str,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    request.state.auth = ctx
    await _collection(request, collection_id, ctx)
    await _service(request).delete_collection(collection_id)
    return {"deleted": True, "id": collection_id}


# ----------------------------------------------------------------- documents
@router.get("/{collection_id}/documents", summary="List collection documents")
async def list_documents(
    request: Request,
    collection_id: str,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    await _collection(request, collection_id, ctx)
    documents = await _service(request).list_documents(collection_id)
    return {"count": len(documents), "documents": documents}


@router.post("/{collection_id}/documents",
             summary="Ingest text, a registered-root file, or a URL")
async def ingest_document(
    request: Request,
    collection_id: str,
    body: DocumentIngest,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    request.state.auth = ctx
    coll = await _collection(request, collection_id, ctx)
    service = _service(request)
    provided = sum(1 for item in (body.text is not None, body.path, body.url) if item)
    if provided != 1:
        raise CollectionValidationError(
            "provide exactly one of: text, path (under a registered root), or url")
    started = time.perf_counter()
    if body.path:
        result = await service.ingest_file(collection_id, body.path)
    elif body.url:
        result = await service.ingest_url(collection_id, body.url, title=body.title)
    else:
        result = await service.ingest_text(
            collection_id, body.text or "", title=body.title, uri=body.uri)
    doc = result["document"]
    await _append_ingest(request, ctx, coll, doc, result["status"])
    latency_ms = round((time.perf_counter() - started) * 1000, 2)
    await record_usage(request, endpoint="/collections/documents", status=201,
                       latency_ms=latency_ms, engine="collection",
                       query=doc.get("uri") or doc.get("title"))
    return {
        "status": result["status"],
        "chunks": result["chunks"],
        "document": doc,
        "latency_ms": latency_ms,
    }


@router.get("/{collection_id}/documents/{document_id}",
            summary="Fetch one document including its text")
async def get_document(
    request: Request,
    collection_id: str,
    document_id: str,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    await _collection(request, collection_id, ctx)
    return await _service(request).get_document(collection_id, document_id)


@router.delete("/{collection_id}/documents/{document_id}",
               summary="Remove a document from a collection")
async def delete_document(
    request: Request,
    collection_id: str,
    document_id: str,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    request.state.auth = ctx
    await _collection(request, collection_id, ctx)
    await _service(request).delete_document(collection_id, document_id)
    return {"deleted": True, "id": document_id, "collection_id": collection_id}
