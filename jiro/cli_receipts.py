"""CLI surfaces for 0.6.3 Receipts: verify, collections, audit and migration.

Loaded lazily by :mod:`jiro.cli` so the root help stays fast. Every command
talks to the local SQLite store through :func:`jiro.cli_runtime.open_runtime`;
no server process is needed.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode

import typer

from jiro import __version__
from jiro.cli_runtime import open_runtime
from jiro.errors import JiroError

DISCLAIMER = (
    "Receipts support record-keeping and review, not legal certification, "
    "and do not guarantee source accuracy."
)

STATUS_LABELS = {
    "verified": "verified",
    "partial": "partial",
    "contradicted": "contradicted",
    "unsupported": "unsupported",
    "insufficient_evidence": "insufficient evidence (refused)",
}

# ---------------------------------------------------------------------------
# Shared output helpers
# ---------------------------------------------------------------------------


def _dump_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))


def _error(message: str, code: int = 1) -> "typer.Exit":
    typer.echo(f"Error: {message}", err=True)
    return typer.Exit(code)


def _error_code(exc: JiroError) -> int:
    status = int(getattr(exc, "status_code", 500) or 500)
    if status in (400, 422):
        return 2
    return 1


def _short_hash(value: Any, length: int = 16) -> str:
    text = str(value or "")
    if not text:
        return "—"
    return text if len(text) <= length else text[:length] + "…"


def _fmt_bool(value: Any) -> str:
    return "yes" if value else "no"


def _fmt_ts(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    except Exception:
        return "—"


def _truncate(text: Any, limit: int = 240, *, single_line: bool = True) -> str:
    value = str(text or "")
    if single_line:
        value = " ".join(value.split())
    if len(value) > limit:
        value = value[: limit - 1] + "…"
    return value


# ---------------------------------------------------------------------------
# Verified ask
# ---------------------------------------------------------------------------


def _print_receipt_card(packet: Dict[str, Any]) -> None:
    status = str(packet.get("status") or "unsupported")
    counts = packet.get("counts") or {}
    scope = str(packet.get("scope") or "web")
    typer.echo(f"Receipts · {STATUS_LABELS.get(status, status)}")
    typer.echo(f"Query:   {packet.get('query', '')}")
    typer.echo(
        f"Packet:  {packet.get('id', '—')}  ·  ledger #{packet.get('ledger_seq', '—')}  "
        f"·  scope {scope}"
    )
    typer.echo(f"Hash:    {packet.get('packet_hash', '—')}")
    typer.echo("")
    typer.echo("Answer")
    typer.echo(f"  {packet.get('answer', '')}")
    typer.echo("")

    refusal = packet.get("refusal")
    if refusal:
        typer.echo("Refusal")
        typer.echo(f"  {refusal.get('message', '')}")
        typer.echo(
            f"  reason: {refusal.get('reason', 'unknown')} · type: {refusal.get('type', 'insufficient_evidence')}"
        )
        typer.echo("")

    claims = packet.get("claims") or []
    if claims:
        typer.echo(
            f"Claims ({counts.get('verified', 0)} verified, {counts.get('partial', 0)} partial, "
            f"{counts.get('unsupported', 0)} unsupported)"
        )
        for index, claim in enumerate(claims, start=1):
            claim_status = str(claim.get("status") or "unsupported")
            typer.echo(f"  {index}. [{claim_status}] {claim.get('text', '')}")
            receipt = claim.get("receipt")
            if receipt:
                typer.echo(f"     Quote: \"{_truncate(receipt.get('quote'), 360)}\"")
                label = "private" if receipt.get("source_label") == "private" or receipt.get("source_type") == "collection" else "web"
                typer.echo(
                    f"     Source: [{label}] {receipt.get('title') or receipt.get('url') or 'untitled'}"
                )
                if receipt.get("url"):
                    typer.echo(f"             {receipt.get('url')}")
                span = f"{receipt.get('quote_start', 0)}–{receipt.get('quote_end', 0)}"
                source_bits = [f"span {span}"]
                if receipt.get("snapshot_hash"):
                    source_bits.append(f"snapshot sha256 {receipt.get('snapshot_hash')}")
                source_bits.append("fetched page" if receipt.get("fetched") else "snippet only")
                requested = receipt.get("engine_requested")
                served = receipt.get("engine_served")
                if requested or served:
                    engine = f"{requested} → {served}" if requested and served and requested != served else (served or requested)
                    source_bits.append(f"engine {engine}")
                typer.echo("             " + " · ".join(source_bits))
            else:
                typer.echo("     No supporting quote was found for this claim.")
            flags = [str(flag) for flag in (claim.get("flags") or [])]
            if flags:
                typer.echo("     Flags: " + ", ".join(flags))
        typer.echo("")

    sources = packet.get("sources") or []
    if sources:
        typer.echo(f"Sources ({len(sources)})")
        for index, source in enumerate(sources, start=1):
            label = "private" if source.get("label") == "private" or source.get("source_type") == "collection" else "web"
            typer.echo(f"  [{index}] {label} · {source.get('title') or source.get('url') or 'untitled'}")
            if source.get("url"):
                typer.echo(f"      {source.get('url')}")
            if source.get("snapshot_hash"):
                typer.echo(f"      snapshot sha256 {source.get('snapshot_hash')}")
        typer.echo("")

    engine_requested = packet.get("engine_requested") or "—"
    engine_served = packet.get("engine_served") or "—"
    engine_line = (
        f"{engine_requested} → {engine_served}"
        if engine_requested != engine_served else str(engine_served)
    )
    model = "/".join(x for x in [packet.get("provider") or "", packet.get("model") or ""] if x) or "extractive"
    typer.echo(f"Engine:  {engine_line}  ·  model {model}  ·  latency {packet.get('latency_ms', '—')} ms")
    typer.echo(f"Note:    {packet.get('disclaimer') or DISCLAIMER}")


async def _ask_async(query: str, *, max_sources: int, scope: str,
                     collection_ids: Optional[List[str]], config: Optional[str]) -> Dict[str, Any]:
    async with open_runtime(config) as runtime:
        return await runtime.receipts.ask(
            query,
            max_sources=max_sources,
            scope=scope,
            collection_ids=collection_ids or None,
            principal="cli",
        )


def run_verified_ask(query: str, *, max_sources: int = 5, scope: str = "web",
                     collection_ids: Optional[List[str]] = None,
                     json_output: bool = False,
                     config: Optional[str] = None) -> int:
    """Ask a question and emit the evidence packet with receipts."""
    query = (query or "").strip()
    if not query:
        typer.echo("Error: query is required", err=True)
        return 2
    try:
        packet = asyncio.run(_ask_async(
            query, max_sources=max_sources, scope=scope,
            collection_ids=collection_ids, config=config,
        ))
    except typer.Exit:
        raise
    except JiroError as exc:
        typer.echo(f"Error: {exc.message}", err=True)
        return _error_code(exc)
    except Exception as exc:  # pragma: no cover - defensive CLI boundary
        typer.echo(f"Error: {exc}", err=True)
        return 1
    if json_output:
        _dump_json(packet)
    else:
        _print_receipt_card(packet)
    return 0


# ---------------------------------------------------------------------------
# Verify
# ---------------------------------------------------------------------------


def verify_ok(result: Dict[str, Any]) -> bool:
    """True when a verify response found the target supported and intact."""
    status = str(result.get("status") or "")
    if result.get("packet_id"):
        if not result.get("packet_hash_valid"):
            return False
        if result.get("claim_id"):
            return bool(result.get("quote_valid")) and status in ("verified", "partial")
        counts = result.get("counts") or {}
        if status == "insufficient_evidence":
            return int(counts.get("unsupported") or 0) == 0
        return (status in ("verified", "partial")
                and int(counts.get("unsupported") or 0) == 0)
    return status in ("verified", "partial") and result.get("receipt") is not None


def _print_verify_result(result: Dict[str, Any]) -> None:
    status = str(result.get("status") or "unsupported")
    typer.echo(f"Verification · {STATUS_LABELS.get(status, status)}")
    if result.get("claim"):
        typer.echo(f"Claim:   {result.get('claim')}")
    if result.get("packet_id"):
        typer.echo(f"Packet:  {result.get('packet_id')}")
        typer.echo(f"Packet hash valid: {_fmt_bool(result.get('packet_hash_valid'))}")
    if result.get("claim_id"):
        typer.echo(f"Claim id: {result.get('claim_id')} · quote span valid: {_fmt_bool(result.get('quote_valid'))}")
    if result.get("confidence") is not None:
        typer.echo(f"Confidence: {result.get('confidence')}")
    if result.get("scope"):
        typer.echo(f"Scope:   {result.get('scope')} · sources checked {result.get('sources_checked', 0)}")
    receipt = result.get("receipt")
    if receipt:
        label = "private" if receipt.get("source_label") == "private" or receipt.get("source_type") == "collection" else "web"
        typer.echo(f"Quote:   \"{_truncate(receipt.get('quote'), 500)}\"")
        typer.echo(f"Source:  [{label}] {receipt.get('title') or receipt.get('url') or 'untitled'}")
        if receipt.get("url"):
            typer.echo(f"         {receipt.get('url')}")
        if receipt.get("snapshot_hash"):
            typer.echo(f"Snapshot sha256: {receipt.get('snapshot_hash')}")
        if receipt.get("quote_start") is not None:
            typer.echo(
                f"Span:    {receipt.get('quote_start', 0)}–{receipt.get('quote_end', 0)} · "
                f"{'fetched page' if receipt.get('fetched') else 'snippet only'}"
            )
    flags = result.get("flags") or []
    if flags:
        typer.echo("Flags:   " + ", ".join(str(flag) for flag in flags))
    counts = result.get("counts")
    if isinstance(counts, dict):
        typer.echo(
            f"Claims:  {counts.get('claims', 0)} total · {counts.get('verified', 0)} verified · "
            f"{counts.get('partial', 0)} partial · {counts.get('unsupported', 0)} unsupported"
        )
    claims = result.get("claims") or []
    for index, claim in enumerate(claims, start=1):
        typer.echo(f"  {index}. [{claim.get('status', 'unsupported')}] {_truncate(claim.get('text'), 180)}")
    refusal = result.get("refusal")
    if refusal:
        typer.echo(f"Refusal: {refusal.get('reason', '')} — {refusal.get('message', '')}")
    if result.get("ledger_seq") is not None:
        typer.echo(f"Ledger:  seq #{result.get('ledger_seq')} (hash-chained)")
    typer.echo(f"Note:    {result.get('disclaimer') or DISCLAIMER}")


async def _verify_async(*, claim: Optional[str], packet_id: Optional[str],
                        claim_id: Optional[str], scope: Optional[str],
                        collection_ids: Optional[List[str]],
                        max_sources: int, config: Optional[str]) -> Dict[str, Any]:
    async with open_runtime(config) as runtime:
        return await runtime.receipts.verify(
            claim=claim,
            packet_id=packet_id,
            claim_id=claim_id,
            scope=scope,
            collection_ids=collection_ids or None,
            max_sources=max_sources,
            principal="cli",
        )


def run_verify(*, claim: Optional[str] = None, packet: Optional[str] = None,
               claim_id: Optional[str] = None, scope: Optional[str] = None,
               collection_ids: Optional[List[str]] = None,
               max_sources: int = 4, json_output: bool = False,
               config: Optional[str] = None) -> int:
    claim = (claim or "").strip() or None
    packet = (packet or "").strip() or None
    claim_id = (claim_id or "").strip() or None
    if not claim and not packet:
        typer.echo(
            "Error: provide a claim to verify, or --packet <id> to re-verify a stored packet",
            err=True,
        )
        return 2
    if claim and packet:
        typer.echo("Error: pass either a claim or --packet, not both", err=True)
        return 2
    if claim_id and not packet:
        typer.echo("Error: --claim-id requires --packet", err=True)
        return 2
    try:
        result = asyncio.run(_verify_async(
            claim=claim, packet_id=packet, claim_id=claim_id,
            scope=scope, collection_ids=collection_ids,
            max_sources=max_sources, config=config,
        ))
    except typer.Exit:
        raise
    except JiroError as exc:
        typer.echo(f"Error: {exc.message}", err=True)
        return _error_code(exc)
    except Exception as exc:  # pragma: no cover - defensive CLI boundary
        typer.echo(f"Error: {exc}", err=True)
        return 1
    if json_output:
        _dump_json(result)
    else:
        _print_verify_result(result)
    return 0 if verify_ok(result) else 1


# ---------------------------------------------------------------------------
# Collections
# ---------------------------------------------------------------------------

collections_app = typer.Typer(
    help="Private local collections: ingest files/URLs, search with FTS5/BM25.",
    no_args_is_help=True,
)


def _print_collection_line(coll: Dict[str, Any]) -> None:
    typer.echo(
        f"  {coll.get('id', '—')}  {coll.get('name', '')}  "
        f"({coll.get('document_count', 0)} docs · {coll.get('chunk_count', 0)} chunks)"
    )
    if coll.get("description"):
        typer.echo(f"      {coll.get('description')}")


@collections_app.command("list")
def collections_list(
    json_output: bool = typer.Option(False, "--json", "-j", help="Print JSON"),
    config: Optional[str] = typer.Option(None, "--config", "-c", help="Path to config.yaml"),
) -> None:
    """List private collections and operator-registered roots."""
    async def _run() -> Dict[str, Any]:
        async with open_runtime(config) as runtime:
            colls = await runtime.collections.list_collections()
            roots = runtime.collections.roots()
            return {"count": len(colls), "collections": colls, "roots": roots}

    try:
        payload = asyncio.run(_run())
    except JiroError as exc:
        raise _error(exc.message, _error_code(exc))
    if json_output:
        _dump_json(payload)
        return
    if not payload["collections"]:
        typer.echo("No collections yet. Create one: jiro collections create \"Notes\"")
    else:
        typer.echo(f"Collections ({payload['count']})")
        for coll in payload["collections"]:
            _print_collection_line(coll)
    if payload["roots"]:
        typer.echo("Registered roots: " + ", ".join(
            f"root://{item['alias']}/ → {item['path']}" for item in payload["roots"]))
    else:
        typer.echo("Registered roots: none (set collections.roots or JIRO_COLLECTION_ROOTS)")


@collections_app.command("create")
def collections_create(
    name: str = typer.Argument(..., help="Collection name"),
    description: str = typer.Option("", "--description", "-d", help="Short description"),
    json_output: bool = typer.Option(False, "--json", "-j", help="Print JSON"),
    config: Optional[str] = typer.Option(None, "--config", "-c", help="Path to config.yaml"),
) -> None:
    """Create a private collection."""
    async def _run() -> Dict[str, Any]:
        async with open_runtime(config) as runtime:
            return await runtime.collections.create_collection(name, description=description)

    try:
        coll = asyncio.run(_run())
    except JiroError as exc:
        raise _error(exc.message, _error_code(exc))
    if json_output:
        _dump_json(coll)
    else:
        typer.echo(f"Created collection {coll['name']} ({coll['id']})")


async def _record_ingest(runtime: Any, collection_id: str, result: Dict[str, Any]) -> Any:
    doc = result.get("document") or {}
    return await runtime.ledger.append(
        event_type="collection_ingest",
        principal="cli",
        query="",
        scope="collection",
        engine_requested="collection",
        engine_served=str(doc.get("source_type") or "document"),
        collection_ids=[collection_id],
        document_ids=[str(doc.get("id", ""))] if doc.get("id") else [],
        urls=[str(doc.get("uri", ""))] if doc.get("uri") else [],
        snapshot_hashes=[str(doc.get("content_sha256", ""))] if doc.get("content_sha256") else [],
        details={
            "status": result.get("status", ""),
            "source_type": doc.get("source_type"),
            "title": doc.get("title", ""),
            "via": "cli",
        },
    )


@collections_app.command("ingest")
def collections_ingest(
    collection_id: str = typer.Argument(..., help="Collection id"),
    source: Optional[str] = typer.Argument(
        None, help="File inside a registered root, root://alias/rel, or '-' for stdin text"
    ),
    url: Optional[str] = typer.Option(None, "--url", help="Fetch a URL (SSRF + robots checked)"),
    text: Optional[str] = typer.Option(None, "--text", help="Inline text (use '-' to read stdin)"),
    title: str = typer.Option("", "--title", help="Document title for URL/text input"),
    json_output: bool = typer.Option(False, "--json", "-j", help="Print JSON"),
    config: Optional[str] = typer.Option(None, "--config", "-c", help="Path to config.yaml"),
) -> None:
    """Ingest a file, URL, or text into a collection."""
    provided = sum(1 for item in (source, url, text) if item is not None)
    if provided != 1:
        raise _error(
            "provide exactly one of: a file path, --url, or --text", 2
        )
    mode = "file"
    if url is not None:
        mode = "url"
    elif text is not None or source == "-":
        mode = "text"
    stdin_text: Optional[str] = None
    if mode == "text":
        if text == "-" or (text is None and source == "-"):
            stdin_text = sys.stdin.read()
        else:
            stdin_text = text or ""

    async def _run() -> Tuple[Dict[str, Any], int]:
        async with open_runtime(config) as runtime:
            if mode == "url":
                result = await runtime.collections.ingest_url(
                    collection_id, str(url or ""), title=title)
            elif mode == "text":
                result = await runtime.collections.ingest_text(
                    collection_id, stdin_text or "", title=title)
            else:
                result = await runtime.collections.ingest_file(
                    collection_id, str(source or ""))
            entry = await _record_ingest(runtime, collection_id, result)
            return result, int(entry.get("seq", 0))

    try:
        result, seq = asyncio.run(_run())
    except JiroError as exc:
        raise _error(exc.message, _error_code(exc))
    doc = result.get("document") or {}
    if json_output:
        _dump_json({**result, "ledger_seq": seq})
        return
    verb = {"created": "Added", "updated": "Updated", "unchanged": "Unchanged (same content hash)"}.get(
        str(result.get("status")), str(result.get("status")))
    typer.echo(
        f"{verb} · {result.get('chunks', 0)} chunk(s) · {doc.get('id', '—')} · "
        f"{doc.get('title') or doc.get('uri') or 'untitled'}"
    )
    if doc.get("content_sha256"):
        typer.echo(f"sha256 {doc.get('content_sha256')} · ledger #{seq}")


@collections_app.command("search")
def collections_search(
    query: str = typer.Argument(..., help="Search query"),
    collection: Optional[str] = typer.Option(
        None, "--collection", "-c", help="Restrict to one collection id (default: all)"
    ),
    limit: int = typer.Option(10, "--limit", "-l", help="Maximum hits (1-50)"),
    json_output: bool = typer.Option(False, "--json", "-j", help="Print JSON"),
    config: Optional[str] = typer.Option(None, "--config", help="Path to config.yaml"),
) -> None:
    """Search private collections with SQLite FTS5 / BM25."""
    limit = max(1, min(int(limit or 10), 50))

    async def _run() -> Dict[str, Any]:
        async with open_runtime(config) as runtime:
            colls = await runtime.collections.list_collections()
            ids = [item["id"] for item in colls]
            if collection:
                if collection not in ids:
                    raise JiroError(f"collection not found: {collection}",
                                    status_code=404, code="not_found")
                ids = [collection]
            hits: List[Dict[str, Any]] = []
            seq: Optional[int] = None
            if ids:
                hits = await runtime.collections.search(
                    query, collection_ids=ids, limit=limit)
                entry = await runtime.ledger.append(
                    event_type="collection_search",
                    principal="cli",
                    query=query,
                    scope="collection",
                    engine_requested="collection",
                    engine_served="sqlite-fts5",
                    collection_ids=ids,
                    document_ids=[h.get("document_id", "") for h in hits],
                    urls=[h.get("uri", "") for h in hits if h.get("uri")],
                    snapshot_hashes=[h.get("content_sha256", "") for h in hits
                                     if h.get("content_sha256")],
                    details={"status": "ok", "hits": len(hits), "via": "cli"},
                )
                seq = int(entry.get("seq", 0))
            return {
                "query": query,
                "count": len(hits),
                "results": hits,
                "collections_searched": len(ids),
                "ledger_seq": seq,
            }

    try:
        payload = asyncio.run(_run())
    except JiroError as exc:
        raise _error(exc.message, _error_code(exc))
    if json_output:
        _dump_json(payload)
        return
    typer.echo(
        f"{payload['count']} hit(s) across {payload['collections_searched']} collection(s) "
        f"· SQLite FTS5 / BM25"
        + (f" · ledger #{payload['ledger_seq']}" if payload.get("ledger_seq") is not None else "")
    )
    for index, hit in enumerate(payload["results"], start=1):
        typer.echo(
            f"  {index}. [{hit.get('collection_name', '')}] {hit.get('title') or hit.get('uri') or 'untitled'} "
            f"· score {float(hit.get('score') or 0):.4f}"
        )
        if hit.get("uri"):
            typer.echo(f"     {hit.get('uri')}")
        typer.echo(f"     {_truncate(hit.get('snippet') or hit.get('text'), 260)}")
        if hit.get("content_sha256"):
            typer.echo(f"     doc {hit.get('document_id', '—')} · chunk {int(hit.get('chunk_index') or 0) + 1} · sha256 {hit.get('content_sha256')}")


@collections_app.command("docs")
@collections_app.command("documents", hidden=True)
def collections_docs(
    collection_id: str = typer.Argument(..., help="Collection id"),
    json_output: bool = typer.Option(False, "--json", "-j", help="Print JSON"),
    config: Optional[str] = typer.Option(None, "--config", "-c", help="Path to config.yaml"),
) -> None:
    """List documents in a collection."""
    async def _run() -> Dict[str, Any]:
        async with open_runtime(config) as runtime:
            await runtime.collections.get_collection(collection_id)
            docs = await runtime.collections.list_documents(collection_id)
            return {"collection_id": collection_id, "count": len(docs), "documents": docs}

    try:
        payload = asyncio.run(_run())
    except JiroError as exc:
        raise _error(exc.message, _error_code(exc))
    if json_output:
        _dump_json(payload)
        return
    if not payload["documents"]:
        typer.echo("No documents in this collection.")
        return
    typer.echo(f"Documents ({payload['count']})")
    for doc in payload["documents"]:
        typer.echo(
            f"  {doc.get('id', '—')}  {doc.get('title') or doc.get('uri') or 'untitled'}  "
            f"· {doc.get('source_type', 'document')} · {doc.get('chunk_count', 0)} chunks"
        )
        if doc.get("uri"):
            typer.echo(f"      {doc.get('uri')} · sha256 {_short_hash(doc.get('content_sha256'), 24)}")


@collections_app.command("doc")
def collections_doc(
    collection_id: str = typer.Argument(..., help="Collection id"),
    document_id: str = typer.Argument(..., help="Document id"),
    json_output: bool = typer.Option(False, "--json", "-j", help="Print JSON"),
    config: Optional[str] = typer.Option(None, "--config", "-c", help="Path to config.yaml"),
) -> None:
    """Show one document with its stored text."""
    async def _run() -> Dict[str, Any]:
        async with open_runtime(config) as runtime:
            return await runtime.collections.get_document(collection_id, document_id)

    try:
        doc = asyncio.run(_run())
    except JiroError as exc:
        raise _error(exc.message, _error_code(exc))
    if json_output:
        _dump_json(doc)
        return
    typer.echo(f"{doc.get('title') or doc.get('uri') or 'Untitled document'}")
    typer.echo(
        f"id {doc.get('id', '—')} · collection {doc.get('collection_name', collection_id)} · "
        f"{doc.get('source_type', 'document')} · {doc.get('chunk_count', 0)} chunks"
    )
    if doc.get("uri"):
        typer.echo(f"uri {doc.get('uri')}")
    if doc.get("content_sha256"):
        typer.echo(f"sha256 {doc.get('content_sha256')}")
    typer.echo("")
    typer.echo(doc.get("content") or "(document has no stored text)")


@collections_app.command("remove-doc")
def collections_remove_doc(
    collection_id: str = typer.Argument(..., help="Collection id"),
    document_id: str = typer.Argument(..., help="Document id"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
    json_output: bool = typer.Option(False, "--json", "-j", help="Print JSON"),
    config: Optional[str] = typer.Option(None, "--config", "-c", help="Path to config.yaml"),
) -> None:
    """Remove one document from a collection."""
    if not yes and not typer.confirm(f"Remove document {document_id} from {collection_id}?"):
        typer.echo("Aborted.")
        raise typer.Exit(1)

    async def _run() -> None:
        async with open_runtime(config) as runtime:
            await runtime.collections.get_collection(collection_id)
            await runtime.collections.delete_document(collection_id, document_id)

    try:
        asyncio.run(_run())
    except JiroError as exc:
        raise _error(exc.message, _error_code(exc))
    if json_output:
        _dump_json({"removed": document_id, "collection_id": collection_id})
        return
    typer.echo(f"Removed document {document_id} from {collection_id}")


@collections_app.command("delete")
def collections_delete(
    collection_id: str = typer.Argument(..., help="Collection id"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
    config: Optional[str] = typer.Option(None, "--config", "-c", help="Path to config.yaml"),
) -> None:
    """Delete a collection and its local index."""
    if not yes and not typer.confirm(
            f"Delete collection {collection_id} and its entire local index?"):
        typer.echo("Aborted.")
        raise typer.Exit(1)

    async def _run() -> None:
        async with open_runtime(config) as runtime:
            await runtime.collections.get_collection(collection_id)
            await runtime.collections.delete_collection(collection_id)

    try:
        asyncio.run(_run())
    except JiroError as exc:
        raise _error(exc.message, _error_code(exc))
    typer.echo(f"Deleted collection {collection_id}")


@collections_app.command("roots")
def collections_roots(
    json_output: bool = typer.Option(False, "--json", "-j", help="Print JSON"),
    config: Optional[str] = typer.Option(None, "--config", "-c", help="Path to config.yaml"),
) -> None:
    """List operator-registered file roots."""
    async def _run() -> List[Dict[str, str]]:
        async with open_runtime(config) as runtime:
            return runtime.collections.roots()

    try:
        roots = asyncio.run(_run())
    except JiroError as exc:
        raise _error(exc.message, _error_code(exc))
    if json_output:
        _dump_json({"roots": roots})
        return
    if not roots:
        typer.echo("No roots registered. Set collections.roots in config or JIRO_COLLECTION_ROOTS.")
        return
    for item in roots:
        typer.echo(f"root://{item['alias']}/  →  {item['path']}")


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------

audit_app = typer.Typer(
    help="Provenance ledger: verify chains, export records, build audit packs.",
    no_args_is_help=True,
)


def run_audit_verify(pack: Optional[str] = None, *,
                     json_output: bool = False,
                     config: Optional[str] = None) -> int:
    """Verify an audit pack zip, or the local hash-chained ledger."""
    if pack:
        from jiro.receipts import verify_audit_pack

        report = verify_audit_pack(pack)
        if json_output:
            _dump_json(report)
        else:
            if report.get("valid"):
                ledger = report.get("ledger") or {}
                typer.echo(
                    f"Audit pack valid · {report.get('packets', 0)} packet(s) · "
                    f"{ledger.get('entries', 0)} ledger entries · "
                    f"{report.get('files_checked', 0)} files checked"
                )
                if ledger.get("head"):
                    typer.echo(f"Ledger head: {ledger.get('head')}")
            else:
                typer.echo("Audit pack INVALID")
                for error in report.get("errors") or []:
                    typer.echo(f"  - {error}")
        return 0 if report.get("valid") else 1

    async def _run() -> Dict[str, Any]:
        async with open_runtime(config) as runtime:
            return await runtime.ledger.verify_chain()

    try:
        result = asyncio.run(_run())
    except JiroError as exc:
        raise _error(exc.message, _error_code(exc))
    if json_output:
        _dump_json(result)
    else:
        if result.get("valid"):
            typer.echo(
                f"Ledger chain valid · {result.get('entries', 0)} entries · "
                f"head {result.get('head') or '(genesis)'}"
            )
        else:
            typer.echo(
                f"Ledger chain INVALID · first broken seq {result.get('first_broken_seq', '?')}"
            )
            for error in result.get("errors") or []:
                typer.echo(f"  - {error}")
    return 0 if result.get("valid") else 1


@audit_app.command("verify")
def audit_verify(
    pack: Optional[str] = typer.Argument(None, help="Audit pack zip (omit to verify the local ledger)"),
    json_output: bool = typer.Option(False, "--json", "-j", help="Print JSON"),
    config: Optional[str] = typer.Option(None, "--config", "-c", help="Path to config.yaml"),
) -> None:
    """Verify an audit pack zip or the local hash-chained ledger."""
    raise typer.Exit(run_audit_verify(pack, json_output=json_output, config=config))


@audit_app.command("export")
def audit_export(
    fmt: str = typer.Option("jsonl", "--format", "-f", help="jsonl (hash-chained) | a12 (record-keeping projection)"),
    out: Optional[str] = typer.Option(None, "--out", "-o", help="Write to this file (default: stdout)"),
    config: Optional[str] = typer.Option(None, "--config", help="Path to config.yaml"),
) -> None:
    """Export the provenance ledger as JSONL or an Article 12-oriented JSON projection."""
    fmt = (fmt or "jsonl").strip().lower()
    if fmt not in ("jsonl", "a12"):
        raise _error("format must be 'jsonl' or 'a12'", 2)

    async def _run() -> str:
        async with open_runtime(config) as runtime:
            if fmt == "jsonl":
                return await runtime.ledger.export_jsonl()
            data = await runtime.ledger.export_a12()
            return json.dumps(data, indent=2, ensure_ascii=False, default=str)

    try:
        text = asyncio.run(_run())
    except JiroError as exc:
        raise _error(exc.message, _error_code(exc))
    if out:
        target = Path(out).expanduser()
        if target.parent and not target.parent.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        typer.echo(f"Wrote {fmt} export to {target} ({len(text.encode('utf-8'))} bytes)")
        return
    typer.echo(text, nl=False)
    if not text.endswith("\n"):
        typer.echo("")


@audit_app.command("pack")
def audit_pack(
    out: Optional[str] = typer.Option(None, "--out", "-o", help="Output zip path"),
    packet: Optional[str] = typer.Option(
        None, "--packet", "-p", help="Bundle only this evidence packet (still includes the full ledger)"
    ),
    config: Optional[str] = typer.Option(None, "--config", help="Path to config.yaml"),
) -> None:
    """Build a verifiable audit pack (ledger, packets, snapshots, methodology, manifest)."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    filename = (
        f"jiro-evidence-{packet}-{stamp}.zip" if packet
        else f"jiro-audit-pack-{stamp}.zip"
    )
    target = Path(out).expanduser() if out else Path.cwd() / filename

    async def _run() -> Tuple[bytes, int]:
        async with open_runtime(config) as runtime:
            data = await runtime.ledger.build_audit_pack(
                runtime.receipts_store,
                version=__version__,
                settings=runtime.settings,
                only_packet_id=packet,
            )
            count = await runtime.ledger.count()
            return data, count

    try:
        data, count = asyncio.run(_run())
    except JiroError as exc:
        raise _error(exc.message, _error_code(exc))
    if target.parent and not target.parent.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    typer.echo(
        f"Audit pack written: {target} ({len(data)} bytes · {count} ledger entries"
        + (f" · packet {packet}" if packet else "") + ")"
    )
    typer.echo("Verify with: jiro audit verify " + str(target))
    typer.echo("Note: supports record-keeping and review, not legal certification.")


# ---------------------------------------------------------------------------
# Google CSE migration checker
# ---------------------------------------------------------------------------

migrate_app = typer.Typer(
    help="Migration helpers (Google Custom Search Engine → Jiro).",
    no_args_is_help=True,
)

CSE_DEADLINE = "2027-01-01"
CSE_SHUTDOWN_NOTE = (
    "Google Custom Search JSON API (Custom Search Engine) shuts down "
    f"{CSE_DEADLINE}."
)

# (CSE parameter, Jiro parameter, status, note)
CSE_PARAM_MAPPING: List[Dict[str, str]] = [
    {"cse": "q", "jiro": "q", "status": "direct",
     "note": "Search query. Max 500 chars in Jiro."},
    {"cse": "num", "jiro": "num", "status": "direct",
     "note": "CSE caps at 10; Jiro accepts 1-100."},
    {"cse": "start", "jiro": "start", "status": "translated",
     "note": "CSE start is 1-based; Jiro start is a 0-based offset (translated: CSE start=1 → Jiro start=0)."},
    {"cse": "safe", "jiro": "safe", "status": "translated",
     "note": "CSE 'active'/'high' → Jiro 'high'; 'medium' → 'medium'; 'off' → 'off'."},
    {"cse": "hl", "jiro": "hl", "status": "direct",
     "note": "Interface/search language code."},
    {"cse": "gl", "jiro": "location", "status": "translated",
     "note": "Country/region code; Jiro uses 'location' (and 'gl')."},
    {"cse": "lr", "jiro": "language", "status": "translated",
     "note": "CSE 'lang_en' → Jiro 'en'."},
    {"cse": "siteSearch", "jiro": "include_domains", "status": "translated",
     "note": "With siteSearchFilter=e maps to exclude_domains instead."},
    {"cse": "searchType", "jiro": "type", "status": "translated",
     "note": "searchType=image → Jiro type=images; omit for web."},
    {"cse": "dateRestrict", "jiro": "time_range", "status": "partial",
     "note": "d1→day, w1→week, m1→month, y1→year; longer windows have no direct equivalent."},
    {"cse": "cx", "jiro": "—", "status": "not portable",
     "note": "Identifies a Programmable Search Engine. Use include_domains for site-restricted engines or ingest trusted sites into private Collections."},
    {"cse": "key", "jiro": "—", "status": "dropped",
     "note": "Jiro never needs a Google key. If Jiro auth is enabled use your Jiro key as 'Authorization: Bearer …'."},
    {"cse": "sort", "jiro": "—", "status": "not supported",
     "note": "CSE sort expressions have no equivalent; results are ranked by Jiro's engines."},
    {"cse": "exactTerms / excludeTerms / orTerms", "jiro": "—", "status": "not supported",
     "note": "Express intent in 'q' instead."},
    {"cse": "fileType", "jiro": "—", "status": "not supported",
     "note": "No file-type filter; mention the type in 'q'."},
    {"cse": "filter / c2coff / disableCnTwTranslation / hq / rights", "jiro": "—", "status": "dropped",
     "note": "Jiro deduplicates and translates results by default."},
    {"cse": "imgSize / imgType / imgColorType / imgDominantColor / lowRange / highRange / linkSite / relatedSite", "jiro": "—", "status": "not supported",
     "note": "Image/price/structured filters are not exposed."},
]

_CSE_SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "env", "__pycache__",
    "dist", "build", ".next", ".nuxt", "coverage", ".mypy_cache", ".pytest_cache",
    ".ruff_cache", "site-packages", "vendor", "target", ".idea", ".vscode",
    ".opencode", "jiro_qa",
}
_CSE_SUFFIXES = {
    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".json", ".jsonc",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env", ".txt", ".md",
    ".sh", ".bash", ".zsh", ".ps1", ".php", ".rb", ".go", ".java", ".kt", ".cs",
    ".html", ".htm", ".vue", ".svelte", ".xml", ".gradle", ".properties",
}
_CSE_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ("endpoint", re.compile(r"googleapis\.com/customsearch|www\.google\.com/cse|cse\.google\.com|/customsearch/v1", re.I)),
    ("cx", re.compile(r"[?&]cx=|['\"]cx['\"]\s*[:=]|\bCSE_CX\b|\bSEARCH_ENGINE_ID\b", re.I)),
    ("key", re.compile(r"[?&]key=[^\s&'\"]*|GOOGLE_CSE|GOOGLE_CUSTOM_SEARCH|CSE_API_KEY|CUSTOM_SEARCH_API", re.I)),
    ("sdk", re.compile(r"googleapiclient|google\.apiclient|@googleapis/customsearch|customsearch", re.I)),
]
def _scan_cse(path: Path) -> Dict[str, Any]:
    files: List[Path] = []
    if path.is_file():
        files = [path]
    elif path.is_dir():
        for root, dirs, names in os.walk(path):
            dirs[:] = sorted(d for d in dirs if d not in _CSE_SKIP_DIRS and not d.startswith(".git"))
            for name in sorted(names):
                file_path = Path(root) / name
                suffixes = file_path.suffix.lower()
                if suffixes in _CSE_SUFFIXES or name.startswith(".env"):
                    files.append(file_path)
                    if len(files) >= 2000:
                        break
            if len(files) >= 2000:
                break
    else:
        raise FileNotFoundError(str(path))

    findings: List[Dict[str, Any]] = []
    files_scanned = 0
    files_skipped = 0
    for file_path in files:
        try:
            if file_path.stat().st_size > 1_000_000:
                files_skipped += 1
                continue
            raw = file_path.read_bytes()
            if b"\x00" in raw[:4096]:
                files_skipped += 1
                continue
            content = raw.decode("utf-8", errors="replace")
        except OSError:
            files_skipped += 1
            continue
        files_scanned += 1
        for line_no, line in enumerate(content.splitlines(), start=1):
            matched = [name for name, pattern in _CSE_PATTERNS if pattern.search(line)]
            if not matched:
                continue
            findings.append({
                "file": str(file_path),
                "line": line_no,
                "markers": matched,
                "excerpt": _truncate(line.strip(), 180),
            })
            if len(findings) >= 100:
                break
        if len(findings) >= 100:
            break
    return {
        "path": str(path),
        "files_scanned": files_scanned,
        "files_skipped": files_skipped,
        "findings": findings,
        "findings_count": len(findings),
        "detected": bool(findings),
    }


def _translate_cse_params(query_string: str, base_url: str) -> Dict[str, Any]:
    """Translate CSE query parameters to a Jiro /search.json request."""
    pairs = parse_qsl((query_string or "").lstrip("?"), keep_blank_values=True)
    mapped_params: Dict[str, Any] = {"q": "", "num": 10, "start": 0, "type": "web"}
    explicit: set[str] = set()
    mapped: List[Dict[str, Any]] = []
    deviations: List[Dict[str, str]] = []
    ignored: List[str] = []
    site_search: Optional[str] = None
    site_filter = "i"

    for key, value in pairs:
        low = key.strip().lower()
        val = (value or "").strip()
        if low == "sitesearchfilter":
            site_filter = (val or "i").lower()
            continue
        if low == "sitesearch":
            site_search = val
            continue
        if low == "q":
            mapped_params["q"] = val
            explicit.add("q")
            mapped.append({"from": key, "to": "q", "value": val, "note": "direct"})
        elif low == "num":
            try:
                number = max(1, min(int(val), 100))
            except ValueError:
                number = 10
            mapped_params["num"] = number
            explicit.add("num")
            mapped.append({"from": key, "to": "num", "value": number,
                           "note": "direct (CSE caps at 10; Jiro accepts 1-100)"})
        elif low == "start":
            try:
                offset = max(0, int(val) - 1)
            except ValueError:
                offset = 0
            mapped_params["start"] = offset
            explicit.add("start")
            mapped.append({"from": key, "to": "start", "value": offset,
                           "note": "translated from CSE 1-based start to Jiro 0-based offset"})
        elif low == "safe":
            safe_val = {"active": "high", "high": "high", "medium": "medium",
                        "off": "off"}.get(val.lower(), "off")
            mapped_params["safe"] = safe_val
            explicit.add("safe")
            mapped.append({"from": key, "to": "safe", "value": safe_val,
                           "note": f"translated from CSE safe={val}"})
        elif low == "hl":
            mapped_params["hl"] = val or "en"
            explicit.add("hl")
            mapped.append({"from": key, "to": "hl", "value": val, "note": "direct"})
        elif low == "gl":
            mapped_params["location"] = val.lower()
            explicit.add("location")
            mapped.append({"from": key, "to": "location", "value": val.lower(),
                           "note": "translated to Jiro location"})
        elif low == "lr":
            lang = val.lower().removeprefix("lang_") or "en"
            mapped_params["language"] = lang
            explicit.add("language")
            mapped.append({"from": key, "to": "language", "value": lang,
                           "note": f"translated from CSE lr={val}"})
        elif low == "searchtype":
            type_val = {"image": "images", "web": "web"}.get(val.lower())
            if type_val:
                mapped_params["type"] = type_val
                explicit.add("type")
                mapped.append({"from": key, "to": "type", "value": type_val,
                               "note": f"translated from CSE searchType={val}"})
            if val.lower() not in ("image", "web"):
                deviations.append({"param": key, "value": val,
                                   "impact": "searchType value has no direct Jiro equivalent",
                                   "workaround": "Use type=web or type=images explicitly."})
        elif low == "daterestrict":
            time_range = {"d1": "day", "w1": "week", "m1": "month",
                          "y1": "year"}.get(val.lower())
            if time_range:
                mapped_params["time_range"] = time_range
                explicit.add("time_range")
                mapped.append({"from": key, "to": "time_range", "value": time_range,
                               "note": "translated from CSE dateRestrict"})
                deviations.append({"param": key, "value": val,
                                   "impact": "Jiro time_range uses rolling windows, not exact date cutoffs",
                                   "workaround": "Use start_date/end_date for exact bounds."})
            else:
                deviations.append({"param": key, "value": val,
                                   "impact": "dateRestrict window has no direct equivalent",
                                   "workaround": "Set start_date (YYYY-MM-DD) explicitly."})
        elif low == "cx":
            deviations.append({"param": key, "value": val,
                               "impact": "Programmable Search Engine id is not portable",
                               "workaround": "Use include_domains for a site-restricted engine, or ingest trusted sites into private Collections."})
        elif low == "key":
            ignored.append(key)
            deviations.append({"param": key, "value": "(redacted)",
                               "impact": "Google API key is dropped (Jiro has no Google dependency)",
                               "workaround": "If Jiro auth is enabled, send Authorization: Bearer <jiro-key>."})
        elif low in ("exactterms", "excludeterms", "orterms"):
            deviations.append({"param": key, "value": val,
                               "impact": "CSE term operators are not supported separately",
                               "workaround": "Express it in q (e.g. quotes or '-' terms)."})
        elif low == "filetype":
            deviations.append({"param": key, "value": val,
                               "impact": "fileType filter is not supported",
                               "workaround": "Add the file type to q, or ingest files into private Collections."})
        elif low == "sort":
            deviations.append({"param": key, "value": val,
                               "impact": "CSE sort expressions are not supported",
                               "workaround": "Results use Jiro engine ranking."})
        elif low in ("filter", "c2coff", "disablecntwtranslation", "hq", "rights"):
            ignored.append(key)
        else:
            deviations.append({"param": key, "value": val,
                               "impact": "unsupported CSE parameter (ignored)",
                               "workaround": "Remove it or express the intent in q."})
            ignored.append(key)

    if site_search:
        target = "exclude_domains" if site_filter in ("e", "exclude") else "include_domains"
        mapped_params[target] = site_search
        explicit.add(target)
        mapped.append({"from": "siteSearch", "to": target, "value": site_search,
                       "note": "translated from CSE siteSearch"
                               + (" (siteSearchFilter=e)" if target == "exclude_domains" else "")})
    elif site_filter in ("e", "exclude"):
        deviations.append({"param": "siteSearchFilter", "value": site_filter,
                           "impact": "exclude mode without siteSearch has no effect",
                           "workaround": "Remove siteSearchFilter or add siteSearch."})
    if pairs and not mapped_params.get("q"):
        deviations.insert(0, {"param": "q", "value": "",
                              "impact": "CSE requires q; Jiro also requires q",
                              "workaround": "Provide a non-empty q parameter."})

    flat: List[Tuple[str, str]] = []
    for key, value in mapped_params.items():
        if key == "q" and not value:
            continue
        flat.append((key, str(value)))
    encoded = urlencode(flat)
    url = (base_url.rstrip("/") + "/search.json"
           + ("?" + encoded if encoded else ""))
    return {
        "input": {key: value for key, value in pairs},
        "mapped_params": {key: mapped_params[key] for key in mapped_params
                          if key in explicit},
        "mapped": mapped,
        "deviations": deviations,
        "ignored": ignored,
        "query_string": encoded,
        "url": url,
    }


def _print_mapping_table() -> None:
    typer.echo("Parameter mapping (Google CSE → Jiro /search.json)")
    for row in CSE_PARAM_MAPPING:
        typer.echo(f"  {row['cse']:<42} → {row['jiro']:<18} [{row['status']}] {row['note']}")


def run_migrate_cse(*, path: str = ".", params: Optional[str] = None,
                    base_url: str = "http://127.0.0.1:8000",
                    json_output: bool = False) -> int:
    target = Path(path or ".").expanduser()
    scan: Optional[Dict[str, Any]] = None
    scan_error: Optional[str] = None
    if path:
        try:
            scan = _scan_cse(target)
        except FileNotFoundError:
            scan_error = f"path not found: {target}"
            if params is None:
                typer.echo(f"Error: {scan_error}", err=True)
                return 2
    translation = _translate_cse_params(params, base_url) if params is not None else None
    payload = {
        "schema": "jiro.cse-migration/v1",
        "cse_shutdown": CSE_DEADLINE,
        "note": CSE_SHUTDOWN_NOTE,
        "scan": scan,
        "translation": translation,
        "mapping": CSE_PARAM_MAPPING,
    }
    if json_output:
        _dump_json(payload)
        return 0

    typer.echo("Google CSE → Jiro migration check")
    typer.echo(CSE_SHUTDOWN_NOTE)
    if scan_error:
        typer.echo(f"Scan skipped: {scan_error}")
    elif scan is not None:
        typer.echo(
            f"Scanned {scan['files_scanned']} file(s) under {scan['path']}: "
            f"{scan['findings_count']} CSE reference(s)"
            + (f" (showing first 20 of {scan['findings_count']})" if scan["findings_count"] > 20 else "")
        )
        if not scan["findings"]:
            typer.echo("  No Google CSE usage detected.")
        for finding in scan["findings"][:20]:
            typer.echo(
                f"  {finding['file']}:{finding['line']} [{', '.join(finding['markers'])}] "
                f"{finding['excerpt']}"
            )
    if translation is not None:
        typer.echo("")
        if translation["mapped"]:
            typer.echo("Translated parameters")
            for item in translation["mapped"]:
                typer.echo(
                    f"  {item['from']} → {item['to']} = {item['value']}  ({item['note']})"
                )
        if translation["deviations"]:
            typer.echo("Deviations to review")
            for item in translation["deviations"]:
                typer.echo(f"  ! {item['param']}: {item['impact']}")
                typer.echo(f"    fix: {item['workaround']}")
        typer.echo("")
        typer.echo(f"Jiro request: {translation['url']}")
    typer.echo("")
    _print_mapping_table()
    typer.echo("")
    typer.echo("Drop-in endpoint: GET /search.json returns SerpAPI-compatible JSON "
               "(search_metadata, organic_results).")
    return 0


@migrate_app.command("cse")
def migrate_cse(
    path: str = typer.Option(
        ".", "--path", "-p",
        help="Directory or file to scan for Google CSE references (default: current directory)",
    ),
    params: Optional[str] = typer.Option(
        None, "--params",
        help="CSE query string to translate, e.g. 'q=ai+act&cx=abc&num=5&start=1'",
    ),
    base_url: str = typer.Option(
        "http://127.0.0.1:8000", "--base-url",
        help="Jiro server base URL used in the generated request",
    ),
    json_output: bool = typer.Option(False, "--json", "-j", help="Print JSON"),
) -> None:
    """Check Google CSE usage and translate CSE query parameters to Jiro."""
    raise typer.Exit(run_migrate_cse(
        path=path, params=params, base_url=base_url, json_output=json_output,
    ))


@migrate_app.command("mapping")
def migrate_mapping(
    json_output: bool = typer.Option(False, "--json", "-j", help="Print JSON"),
) -> None:
    """Show the Google CSE → Jiro parameter mapping table."""
    if json_output:
        _dump_json({"cse_shutdown": CSE_DEADLINE, "mapping": CSE_PARAM_MAPPING})
        return
    typer.echo(CSE_SHUTDOWN_NOTE)
    typer.echo("")
    _print_mapping_table()
