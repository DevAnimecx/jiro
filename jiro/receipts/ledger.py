"""Append-only, hash-chained provenance ledger and audit packs.

Every retrieval (ask, verify, collection search) appends one entry. Entries are
chained with SHA-256 (``entry_hash`` covers ``prev_hash`` plus the canonical
payload) so removing or editing any record breaks verification.

The ``a12`` export and audit pack support record-keeping (mapped to the kind of
retrieval logs the EU AI Act Article 12 discusses). They are not a legal
certification or compliance opinion.
"""

from __future__ import annotations

import hashlib
import io
import json
import secrets
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from jiro.db import Database

from .util import (
    canonical_json,
    iso_utc,
    redact_secrets,
    sha256_bytes,
)

METHODOLOGY_MD = """# Jiro Receipts — Audit Pack Methodology

This pack is generated locally by Jiro. It contains no telemetry and calls no
external services during export or verification.

## Chain

- The retrieval ledger is append-only. SQLite triggers reject UPDATE/DELETE.
- Each entry stores `seq`, `prev_hash`, the canonical event payload, and
  `entry_hash = SHA-256(prev_hash + "\\n" + canonical_json(payload))`.
- `seq` starts at 1 and is contiguous. The genesis `prev_hash` is empty string.
- Verification recomputes every hash and checks linkage from seq 1.

## Pack contents

- `manifest.json` — SHA-256 of every other file in the pack.
- `ledger.jsonl` — one JSON object per ledger entry, in seq order.
- `ledger_a12.json` — record-keeping-oriented projection of the same entries.
- `packets/*.json` — evidence packets; each carries `packet_hash`, the
  SHA-256 of the packet with the `packet_hash` field removed.
- `snapshots/*.json` — source text a receipt quote was checked against, keyed
  by its SHA-256.
- `verification_report.json` — checks run at export time.
- `version.json`, `methodology.md`, `config.redacted.json` (secrets removed).

## Scope

The `a12` projection follows the shape of record-keeping logs (event time,
actor, action, resource, outcome, evidence hashes). It supports
record-keeping and review; it is not a legal certification, nor a guarantee
that a source is accurate. Always retain the underlying sources you rely on.
"""

_LEDGER_COLUMNS = (
    "id", "seq", "created_at", "event_type", "principal", "query", "scope",
    "engine_requested", "engine_served", "skipped_reasons", "collection_ids",
    "document_ids", "urls", "snapshot_hashes", "quote_spans",
    "extractor_version", "model_version", "retention", "packet_id", "details",
    "prev_hash", "entry_hash",
)
_JSON_FIELDS = {
    "skipped_reasons": list,
    "collection_ids": list,
    "document_ids": list,
    "urls": list,
    "snapshot_hashes": list,
    "quote_spans": list,
    "details": dict,
}


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _coerce_list(value: Any) -> List[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _coerce_dict(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    return {}


def _entry_payload(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Canonical hashed portion of a ledger entry (everything but chain links)."""
    return {
        "created_at": float(entry["created_at"]),
        "event_type": str(entry["event_type"]),
        "principal": str(entry.get("principal") or "anonymous"),
        "query": str(entry.get("query") or ""),
        "scope": str(entry.get("scope") or ""),
        "engine_requested": str(entry.get("engine_requested") or ""),
        "engine_served": str(entry.get("engine_served") or ""),
        "skipped_reasons": _coerce_list(entry.get("skipped_reasons")),
        "collection_ids": [str(x) for x in _coerce_list(entry.get("collection_ids"))],
        "document_ids": [str(x) for x in _coerce_list(entry.get("document_ids"))],
        "urls": [str(x) for x in _coerce_list(entry.get("urls"))],
        "snapshot_hashes": [str(x) for x in _coerce_list(entry.get("snapshot_hashes"))],
        "quote_spans": _coerce_list(entry.get("quote_spans")),
        "extractor_version": str(entry.get("extractor_version") or "jiro-receipts/1"),
        "model_version": str(entry.get("model_version") or ""),
        "retention": str(entry.get("retention") or "indefinite"),
        "packet_id": str(entry.get("packet_id") or ""),
        "details": _coerce_dict(entry.get("details")),
    }


def compute_entry_hash(prev_hash: str, payload: Dict[str, Any]) -> str:
    material = (prev_hash or "") + "\n" + canonical_json(payload)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _row_to_entry(row: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for col in _LEDGER_COLUMNS:
        out[col] = row[col]
    for field in _JSON_FIELDS:
        raw = out.get(field)
        if isinstance(raw, str):
            try:
                out[field] = json.loads(raw)
            except Exception:
                out[field] = [] if field != "details" else {}
        elif raw is None:
            out[field] = [] if field != "details" else {}
    out["seq"] = int(out.get("seq") or 0)
    out["created_at"] = float(out.get("created_at") or 0.0)
    return out


def _verify_entries(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    errors: List[str] = []
    first_broken: Optional[int] = None
    prev = ""
    expected_seq = 1
    for entry in entries:
        seq = int(entry.get("seq") or 0)
        if seq != expected_seq:
            errors.append(f"seq gap: expected {expected_seq}, found {seq}")
            if first_broken is None:
                first_broken = expected_seq
        payload = _entry_payload(entry)
        expected_hash = compute_entry_hash(prev, payload)
        stored_hash = str(entry.get("entry_hash") or "")
        stored_prev = str(entry.get("prev_hash") or "")
        if stored_prev != prev:
            errors.append(f"seq {seq}: prev_hash mismatch")
            if first_broken is None:
                first_broken = seq
        if stored_hash != expected_hash:
            errors.append(f"seq {seq}: entry_hash mismatch")
            if first_broken is None:
                first_broken = seq
        prev = stored_hash
        expected_seq = seq + 1
    return {
        "valid": not errors,
        "entries": len(entries),
        "head": prev,
        "first_broken_seq": first_broken,
        "errors": errors[:25],
    }


def verify_jsonl(text: str) -> Dict[str, Any]:
    entries: List[Dict[str, Any]] = []
    try:
        for idx, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            entries.append(json.loads(line))
    except Exception as exc:
        return {
            "valid": False, "entries": len(entries), "head": "",
            "first_broken_seq": None, "errors": [f"invalid JSONL: {exc}"],
        }
    return _verify_entries(entries)


class ProvenanceLedger:
    """Hash-chained SQLite ledger shared by ask/verify/collection search."""

    def __init__(self, db: Database, *, retention: str = "indefinite") -> None:
        self.db = db
        self.retention = retention or "indefinite"

    async def append(
        self,
        *,
        event_type: str,
        principal: str = "anonymous",
        query: str = "",
        scope: str = "",
        engine_requested: str = "",
        engine_served: str = "",
        skipped_reasons: Optional[List[Any]] = None,
        collection_ids: Optional[List[str]] = None,
        document_ids: Optional[List[str]] = None,
        urls: Optional[List[str]] = None,
        snapshot_hashes: Optional[List[str]] = None,
        quote_spans: Optional[List[Dict[str, Any]]] = None,
        extractor_version: str = "jiro-receipts/1",
        model_version: str = "",
        retention: Optional[str] = None,
        packet_id: str = "",
        details: Optional[Dict[str, Any]] = None,
        created_at: Optional[float] = None,
    ) -> Dict[str, Any]:
        created = float(created_at if created_at is not None else time.time())
        payload = _entry_payload({
            "created_at": created,
            "event_type": event_type,
            "principal": principal,
            "query": query,
            "scope": scope,
            "engine_requested": engine_requested,
            "engine_served": engine_served,
            "skipped_reasons": skipped_reasons or [],
            "collection_ids": collection_ids or [],
            "document_ids": document_ids or [],
            "urls": urls or [],
            "snapshot_hashes": snapshot_hashes or [],
            "quote_spans": quote_spans or [],
            "extractor_version": extractor_version,
            "model_version": model_version,
            "retention": retention or self.retention,
            "packet_id": packet_id,
            "details": details or {},
        })
        entry_id = f"led_{secrets.token_hex(8)}"
        async with self.db.transaction() as conn:
            cursor = await conn.execute(
                "SELECT seq, entry_hash FROM retrieval_ledger "
                "ORDER BY seq DESC LIMIT 1")
            last = await cursor.fetchone()
            prev_hash = str(last["entry_hash"]) if last else ""
            seq = (int(last["seq"]) + 1) if last else 1
            entry_hash = compute_entry_hash(prev_hash, payload)
            await conn.execute(
                "INSERT INTO retrieval_ledger "
                "(id, seq, created_at, event_type, principal, query, scope, "
                " engine_requested, engine_served, skipped_reasons, collection_ids, "
                " document_ids, urls, snapshot_hashes, quote_spans, "
                " extractor_version, model_version, retention, packet_id, details, "
                " prev_hash, entry_hash) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    entry_id, seq, payload["created_at"], payload["event_type"],
                    payload["principal"], payload["query"], payload["scope"],
                    payload["engine_requested"], payload["engine_served"],
                    _dumps(payload["skipped_reasons"]),
                    _dumps(payload["collection_ids"]),
                    _dumps(payload["document_ids"]),
                    _dumps(payload["urls"]),
                    _dumps(payload["snapshot_hashes"]),
                    _dumps(payload["quote_spans"]),
                    payload["extractor_version"], payload["model_version"],
                    payload["retention"], payload["packet_id"],
                    _dumps(payload["details"]), prev_hash, entry_hash,
                ),
            )
        return {
            "id": entry_id, "seq": seq, **payload,
            "prev_hash": prev_hash, "entry_hash": entry_hash,
        }

    async def count(self) -> int:
        row = await self.db.fetchone("SELECT COUNT(*) AS n FROM retrieval_ledger")
        return int(row["n"]) if row else 0

    async def head(self) -> Optional[Dict[str, Any]]:
        row = await self.db.fetchone(
            "SELECT * FROM retrieval_ledger ORDER BY seq DESC LIMIT 1")
        return _row_to_entry(row) if row else None

    async def list_entries(self, *, limit: int = 100,
                           event_type: Optional[str] = None,
                           packet_id: Optional[str] = None) -> List[Dict[str, Any]]:
        limit = max(1, min(int(limit or 100), 5000))
        clauses: List[str] = []
        params: List[Any] = []
        if event_type:
            clauses.append("event_type = ?")
            params.append(event_type)
        if packet_id:
            clauses.append("packet_id = ?")
            params.append(packet_id)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"SELECT * FROM retrieval_ledger{where} ORDER BY seq DESC LIMIT ?"
        rows = await self.db.fetchall(sql, tuple(params) + (limit,))
        return [_row_to_entry(r) for r in rows]

    async def all_entries(self) -> List[Dict[str, Any]]:
        rows = await self.db.fetchall(
            "SELECT * FROM retrieval_ledger ORDER BY seq ASC")
        return [_row_to_entry(r) for r in rows]

    async def verify_chain(self) -> Dict[str, Any]:
        entries = await self.all_entries()
        return _verify_entries(entries)

    async def export_jsonl(self) -> str:
        entries = await self.all_entries()
        return "".join(canonical_json(entry) + "\n" for entry in entries)

    async def export_a12(self) -> Dict[str, Any]:
        entries = await self.all_entries()
        chain = _verify_entries(entries)
        records: List[Dict[str, Any]] = []
        for entry in entries:
            details = entry.get("details") or {}
            records.append({
                "recordId": entry.get("id", ""),
                "sequence": entry.get("seq"),
                "eventTime": iso_utc(entry.get("created_at") or 0),
                "action": entry.get("event_type", ""),
                "actor": entry.get("principal", ""),
                "resource": {
                    "query": entry.get("query", ""),
                    "scope": entry.get("scope", ""),
                    "collectionIds": entry.get("collection_ids") or [],
                    "urls": entry.get("urls") or [],
                    "packetId": entry.get("packet_id", ""),
                },
                "outcome": details.get("status", "recorded"),
                "evidence": {
                    "snapshotHashes": entry.get("snapshot_hashes") or [],
                    "quoteSpans": entry.get("quote_spans") or [],
                    "packetHash": details.get("packet_hash", ""),
                },
                "engine": {
                    "requested": entry.get("engine_requested", ""),
                    "served": entry.get("engine_served", ""),
                    "skippedReasons": entry.get("skipped_reasons") or [],
                },
                "system": {
                    "extractorVersion": entry.get("extractor_version", ""),
                    "modelVersion": entry.get("model_version", ""),
                    "retention": entry.get("retention", ""),
                },
                "previousRecordHash": entry.get("prev_hash", ""),
                "recordHash": entry.get("entry_hash", ""),
            })
        return {
            "schema": "jiro.a12/v1",
            "generatedAt": iso_utc(time.time()),
            "description": (
                "Record-keeping export shaped for EU AI Act Article 12-style "
                "logging review."
            ),
            "limitation": (
                "Supports record-keeping and review. Not a legal certification "
                "or compliance opinion."
            ),
            "chain": {
                "algorithm": "sha256(prev_hash + '\\n' + canonical_json(payload))",
                "valid": chain["valid"],
                "entries": chain["entries"],
                "head": chain["head"],
                "first_broken_seq": chain["first_broken_seq"],
            },
            "records": records,
        }

    async def build_audit_pack(self, store: Any, *, version: str = "",
                               settings: Any = None,
                               only_packet_id: Optional[str] = None) -> bytes:
        """Create a verifiable zip with ledger, packets, snapshots and manifest.

        When ``only_packet_id`` is set the pack is a single-answer evidence
        bundle: it carries that packet's snapshots, still including the full
        ledger so its hash chain verifies from seq 1.
        """
        entries = await self.all_entries()
        chain = _verify_entries(entries)
        ledger_jsonl = "".join(canonical_json(e) + "\n" for e in entries)
        a12 = await self.export_a12()
        packets = await store.all_packets()
        if only_packet_id:
            packets = [p for p in packets if p.get("id") == only_packet_id]

        packet_checks: List[Dict[str, Any]] = []
        snapshot_hashes: List[str] = []
        for packet in packets:
            ok = verify_packet_file(packet)
            packet_checks.append({
                "packet_id": packet.get("id", ""),
                "valid": ok,
                "packet_hash": packet.get("packet_hash", ""),
            })
            for src in packet.get("sources") or []:
                digest = src.get("snapshot_hash")
                if digest and digest not in snapshot_hashes:
                    snapshot_hashes.append(digest)
            for claim in packet.get("claims") or []:
                digest = (claim.get("receipt") or {}).get("snapshot_hash")
                if digest and digest not in snapshot_hashes:
                    snapshot_hashes.append(digest)
        if only_packet_id:
            # Evidence bundle: only snapshots referenced by the selected packet.
            wanted: List[str] = []
            for packet in packets:
                for src in packet.get("sources") or []:
                    digest = src.get("snapshot_hash")
                    if digest and digest not in wanted:
                        wanted.append(digest)
                for claim in packet.get("claims") or []:
                    digest = (claim.get("receipt") or {}).get("snapshot_hash")
                    if digest and digest not in wanted:
                        wanted.append(digest)
            snapshot_hashes = wanted
        for entry in entries:
            for digest in entry.get("snapshot_hashes") or []:
                if digest and digest not in snapshot_hashes and not only_packet_id:
                    snapshot_hashes.append(digest)

        snapshots: Dict[str, Dict[str, Any]] = await store.list_snapshots(snapshot_hashes)
        snapshot_checks = [
            {"hash": digest, "present": digest in snapshots}
            for digest in snapshot_hashes
        ]
        created_at = time.time()
        verification_report = {
            "generated_at": created_at,
            "generated_at_iso": iso_utc(created_at),
            "ledger": chain,
            "packets": packet_checks,
            "snapshots": snapshot_checks,
            "valid": (
                chain["valid"]
                and all(c["valid"] for c in packet_checks)
                and all(c["present"] for c in snapshot_checks)
            ),
        }
        config_payload: Dict[str, Any] = {}
        if settings is not None:
            try:
                raw = settings.dump() if hasattr(settings, "dump") else dict(settings)
                config_payload = redact_secrets(raw)
            except Exception:
                config_payload = {}

        files: Dict[str, bytes] = {}
        files["ledger.jsonl"] = ledger_jsonl.encode("utf-8")
        files["ledger_a12.json"] = json.dumps(
            a12, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
        files["verification_report.json"] = json.dumps(
            verification_report, ensure_ascii=False, indent=2, sort_keys=True
        ).encode("utf-8")
        files["methodology.md"] = METHODOLOGY_MD.encode("utf-8")
        files["version.json"] = json.dumps({
            "jiro_version": version,
            "schema": "jiro.audit-pack/v1",
            "receipts_schema": "jiro.receipts/v1",
            "a12_schema": "jiro.a12/v1",
            "created_at": created_at,
            "created_at_iso": iso_utc(created_at),
        }, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
        files["config.redacted.json"] = json.dumps(
            config_payload, ensure_ascii=False, indent=2, sort_keys=True
        ).encode("utf-8")
        for packet in packets:
            pid = str(packet.get("id") or "packet")
            files[f"packets/{pid}.json"] = json.dumps(
                packet, ensure_ascii=False, indent=2, sort_keys=True, default=str
            ).encode("utf-8")
        for digest, snap in snapshots.items():
            files[f"snapshots/{digest}.json"] = json.dumps(
                snap, ensure_ascii=False, indent=2, sort_keys=True, default=str
            ).encode("utf-8")

        manifest = {
            "schema": "jiro.audit-pack/v1",
            "created_at": created_at,
            "created_at_iso": iso_utc(created_at),
            "jiro_version": version,
            "ledger_entries": len(entries),
            "ledger_head": chain["head"],
            "packets": len(packets),
            "snapshots": len(snapshots),
            "files": {name: sha256_bytes(data) for name, data in sorted(files.items())},
            "note": (
                "Audit pack supports record-keeping and review; it is not a "
                "legal certification."
            ),
        }
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name, data in sorted(files.items()):
                zf.writestr(name, data)
            zf.writestr("manifest.json", json.dumps(
                manifest, ensure_ascii=False, indent=2, sort_keys=True))
        return buf.getvalue()


def verify_packet_file(packet: Dict[str, Any]) -> bool:
    from .packet import verify_packet_hash
    return verify_packet_hash(packet)


def verify_audit_pack(source: Any) -> Dict[str, Any]:
    """Verify an audit pack from a path, bytes, or file-like object.

    Checks manifest file hashes, ledger chain integrity, embedded packet hashes
    and that every snapshot referenced by a packet is included.
    """
    errors: List[str] = []
    try:
        if isinstance(source, (str, Path)):
            zf = zipfile.ZipFile(Path(source), "r")
        elif isinstance(source, (bytes, bytearray)):
            zf = zipfile.ZipFile(io.BytesIO(bytes(source)), "r")
        else:
            zf = zipfile.ZipFile(source, "r")
    except Exception as exc:
        return {"valid": False, "errors": [f"cannot open audit pack: {exc}"]}

    with zf:
        names = set(zf.namelist())
        if "manifest.json" not in names:
            return {"valid": False, "errors": ["manifest.json missing"]}
        try:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        except Exception as exc:
            return {"valid": False, "errors": [f"manifest unreadable: {exc}"]}
        files = manifest.get("files") or {}
        for name, expected in sorted(files.items()):
            if name not in names:
                errors.append(f"missing file: {name}")
                continue
            actual = sha256_bytes(zf.read(name))
            if actual != expected:
                errors.append(f"hash mismatch: {name}")
        # Files not listed in the manifest are unexpected.
        for name in sorted(names - set(files) - {"manifest.json"}):
            errors.append(f"unlisted file: {name}")

        ledger_check: Dict[str, Any] = {"valid": False, "entries": 0}
        if "ledger.jsonl" in names:
            ledger_check = verify_jsonl(zf.read("ledger.jsonl").decode("utf-8"))
            if not ledger_check.get("valid"):
                errors.extend(f"ledger: {e}" for e in ledger_check.get("errors", []))
            if manifest.get("ledger_head") not in (None, "", ledger_check.get("head")):
                errors.append("ledger head does not match manifest")
        else:
            errors.append("ledger.jsonl missing")

        packets_ok = 0
        packet_files = sorted(n for n in names if n.startswith("packets/") and n.endswith(".json"))
        for name in packet_files:
            try:
                packet = json.loads(zf.read(name).decode("utf-8"))
            except Exception as exc:
                errors.append(f"{name}: invalid JSON ({exc})")
                continue
            if not verify_packet_file(packet):
                errors.append(f"{name}: packet hash mismatch")
            else:
                packets_ok += 1
            for src in packet.get("sources") or []:
                digest = src.get("snapshot_hash")
                if digest and f"snapshots/{digest}.json" not in names:
                    errors.append(f"{name}: missing snapshot {digest}")

        report = {
            "valid": not errors,
            "errors": errors[:50],
            "manifest_schema": manifest.get("schema", ""),
            "ledger": {
                "valid": ledger_check.get("valid", False),
                "entries": ledger_check.get("entries", 0),
                "head": ledger_check.get("head", ""),
            },
            "packets": len(packet_files),
            "packets_valid": packets_ok,
            "files_checked": len(files),
            "jiro_version": manifest.get("jiro_version", ""),
            "created_at": manifest.get("created_at"),
        }
        return report
