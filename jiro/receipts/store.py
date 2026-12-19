"""SQLite persistence for evidence packets, claims and snapshots."""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from jiro.db import Database

from .packet import compute_packet_hash, packet_summary, verify_packet_hash


class ReceiptsStore:
    """Storage for immutable evidence packets and their source snapshots."""

    def __init__(self, db: Database) -> None:
        self.db = db

    # ----------------------------------------------------------- snapshots
    async def save_snapshot(self, snapshot: Dict[str, Any]) -> str:
        digest = str(snapshot.get("hash") or "")
        if not digest:
            raise ValueError("snapshot hash is required")
        await self.db.execute(
            "INSERT OR IGNORE INTO receipt_snapshots "
            "(hash, url, title, fetched, fetched_at, engine_requested, "
            " engine_served, content, meta) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                digest,
                str(snapshot.get("url") or ""),
                str(snapshot.get("title") or ""),
                1 if snapshot.get("fetched") else 0,
                float(snapshot.get("fetched_at") or time.time()),
                str(snapshot.get("engine_requested") or ""),
                str(snapshot.get("engine_served") or ""),
                str(snapshot.get("content") or ""),
                json.dumps(snapshot.get("meta") or {}, sort_keys=True, default=str),
            ),
        )
        return digest

    async def get_snapshot(self, digest: str) -> Optional[Dict[str, Any]]:
        row = await self.db.fetchone(
            "SELECT * FROM receipt_snapshots WHERE hash = ?", (digest,))
        if not row:
            return None
        out = dict(row)
        out["fetched"] = bool(out.get("fetched"))
        try:
            out["meta"] = json.loads(out.get("meta") or "{}")
        except Exception:
            out["meta"] = {}
        return out

    async def list_snapshots(self, hashes: List[str]) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        for digest in hashes:
            snap = await self.get_snapshot(digest)
            if snap is not None:
                out[digest] = snap
        return out

    # ------------------------------------------------------------- packets
    async def save_packet(self, packet: Dict[str, Any],
                          *, owner_key_id: Optional[str] = None) -> None:
        claims = packet.get("claims") or []
        counts = packet.get("counts") or {}
        packet_json = json.dumps(packet, ensure_ascii=False, sort_keys=True,
                                 default=str)
        async with self.db.transaction() as conn:
            await conn.execute(
                "INSERT INTO evidence_packets "
                "(id, query, answer, status, scope, provider, model, owner_key_id, "
                " refusal_reason, claims_count, verified_count, partial_count, "
                " unsupported_count, latency_ms, created_at, packet_hash, "
                " engine_requested, engine_served, packet_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    packet["id"],
                    packet.get("query", ""),
                    packet.get("answer", ""),
                    packet.get("status", ""),
                    packet.get("scope", "web"),
                    packet.get("provider", ""),
                    packet.get("model", ""),
                    owner_key_id,
                    (packet.get("refusal") or {}).get("reason", ""),
                    int(counts.get("claims", len(claims))),
                    int(counts.get("verified", 0)),
                    int(counts.get("partial", 0)),
                    int(counts.get("unsupported", 0)),
                    float(packet.get("latency_ms") or 0.0),
                    float(packet.get("created_at") or time.time()),
                    packet.get("packet_hash", ""),
                    packet.get("engine_requested", ""),
                    packet.get("engine_served", ""),
                    packet_json,
                ),
            )
            for claim in claims:
                receipt = claim.get("receipt") or {}
                await conn.execute(
                    "INSERT INTO evidence_claims "
                    "(id, packet_id, idx, text, status, confidence, source_url, "
                    " source_title, source_label, quote, quote_start, quote_end, "
                    " snapshot_hash, receipt_id, flags) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        claim.get("id", ""),
                        packet["id"],
                        int(claim.get("index", 0)),
                        claim.get("text", ""),
                        claim.get("status", ""),
                        float(claim.get("confidence") or 0.0),
                        receipt.get("url", ""),
                        receipt.get("title", ""),
                        receipt.get("source_label", ""),
                        receipt.get("quote", ""),
                        int(receipt.get("quote_start") or 0),
                        int(receipt.get("quote_end") or 0),
                        receipt.get("snapshot_hash", ""),
                        receipt.get("id", ""),
                        json.dumps(claim.get("flags") or [], ensure_ascii=False),
                    ),
                )

    async def get_packet(self, packet_id: str) -> Optional[Dict[str, Any]]:
        row = await self.db.fetchone(
            "SELECT packet_json FROM evidence_packets WHERE id = ?", (packet_id,))
        if not row:
            return None
        try:
            return json.loads(row["packet_json"])
        except Exception:
            return None

    async def list_packets(self, *, limit: int = 50,
                           owner_key_id: Optional[str] = None) -> List[Dict[str, Any]]:
        limit = max(1, min(int(limit or 50), 500))
        if owner_key_id is not None:
            rows = await self.db.fetchall(
                "SELECT packet_json FROM evidence_packets "
                "WHERE owner_key_id = ? ORDER BY created_at DESC LIMIT ?",
                (owner_key_id, limit))
        else:
            rows = await self.db.fetchall(
                "SELECT packet_json FROM evidence_packets "
                "ORDER BY created_at DESC LIMIT ?", (limit,))
        out: List[Dict[str, Any]] = []
        for row in rows:
            try:
                out.append(packet_summary(json.loads(row["packet_json"])))
            except Exception:
                continue
        return out

    async def all_packets(self) -> List[Dict[str, Any]]:
        rows = await self.db.fetchall(
            "SELECT packet_json FROM evidence_packets ORDER BY created_at ASC")
        out: List[Dict[str, Any]] = []
        for row in rows:
            try:
                out.append(json.loads(row["packet_json"]))
            except Exception:
                continue
        return out

    async def get_packets_for_ledger(self, packet_ids: List[str]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        seen = set()
        for pid in packet_ids:
            if not pid or pid in seen:
                continue
            seen.add(pid)
            packet = await self.get_packet(pid)
            if packet is not None:
                out.append(packet)
        return out

    async def count(self) -> int:
        row = await self.db.fetchone("SELECT COUNT(*) AS n FROM evidence_packets")
        return int(row["n"]) if row else 0

    async def verify_packet(self, packet_id: str) -> Dict[str, Any]:
        packet = await self.get_packet(packet_id)
        if packet is None:
            return {"packet_id": packet_id, "found": False, "valid": False}
        return {
            "packet_id": packet_id,
            "found": True,
            "valid": verify_packet_hash(packet),
            "expected_hash": packet.get("packet_hash", ""),
            "computed_hash": compute_packet_hash(packet),
            "status": packet.get("status", ""),
            "claims": len(packet.get("claims") or []),
        }
