"""Evidence packet construction (schema jiro.receipts/v1)."""

from __future__ import annotations

import secrets
import time
from typing import Any, Dict, List, Optional

from .claims import evaluate_claim, split_claims
from .util import (
    PACKET_DISCLAIMER,
    RECEIPTS_SCHEMA,
    REFUSAL_PREFIX,
    hash_payload,
)

REFUSAL_ANSWER = (
    f"{REFUSAL_PREFIX} to answer this question. "
    "No fetched source or private document supports a checkable claim yet. "
    "Try a narrower query, add a source to a collection, or enable more sources."
)


def _id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def compute_packet_hash(packet: Dict[str, Any]) -> str:
    # ledger_seq is assigned after the packet body is sealed, so it is not
    # part of the hash; everything describing the answer and receipts is.
    body = {k: v for k, v in packet.items() if k not in ("packet_hash", "ledger_seq")}
    return hash_payload(body)


def finalize_packet(packet: Dict[str, Any]) -> Dict[str, Any]:
    packet["packet_hash"] = compute_packet_hash(packet)
    return packet


def verify_packet_hash(packet: Dict[str, Any]) -> bool:
    expected = packet.get("packet_hash")
    return bool(expected) and expected == compute_packet_hash(packet)


def _usable_sources(sources: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [s for s in sources
            if (s.get("content") or "").strip() or (s.get("snippet") or "").strip()]


def build_refusal_packet(
    *,
    query: str,
    reason: str,
    sources: Optional[List[Dict[str, Any]]] = None,
    claims: Optional[List[Dict[str, Any]]] = None,
    scope: str = "web",
    provider: str = "",
    model: str = "",
    reasoning_steps: Optional[List[Dict[str, Any]]] = None,
    engine_requested: str = "",
    engine_served: str = "",
    skipped_reasons: Optional[List[Any]] = None,
    max_claims: int = 60,
    created_at: Optional[float] = None,
) -> Dict[str, Any]:
    created = float(created_at if created_at is not None else time.time())
    evaluated: List[Dict[str, Any]] = []
    for idx, raw_claim in enumerate(claims or []):
        claim = dict(raw_claim)
        claim["index"] = idx
        claim["id"] = _id("clm")
        evaluated.append(claim)
    packet = {
        "schema": RECEIPTS_SCHEMA,
        "id": _id("pkt"),
        "query": query,
        "answer": REFUSAL_ANSWER,
        "status": "insufficient_evidence",
        "scope": scope,
        "claims": evaluated,
        "sources": sources or [],
        "refusal": {
            "type": "insufficient_evidence",
            "reason": reason,
            "message": REFUSAL_ANSWER,
        },
        "reasoning_steps": reasoning_steps or [],
        "provider": provider,
        "model": model,
        "engine_requested": engine_requested,
        "engine_served": engine_served,
        "skipped_reasons": skipped_reasons or [],
        "counts": {
            "claims": len(evaluated),
            "verified": sum(1 for c in evaluated if c.get("status") == "verified"),
            "partial": sum(1 for c in evaluated if c.get("status") == "partial"),
            "unsupported": sum(1 for c in evaluated if c.get("status") == "unsupported"),
        },
        "has_disagreements": any(c.get("receipt") and c["receipt"].get("disagreements")
                                 for c in evaluated),
        "created_at": created,
        "latency_ms": 0.0,
        "ledger_seq": None,
        "disclaimer": PACKET_DISCLAIMER,
        "max_claims": max_claims,
    }
    return finalize_packet(packet)


def build_evidence_packet(
    *,
    query: str,
    answer: str,
    sources: List[Dict[str, Any]],
    scope: str = "web",
    provider: str = "",
    model: str = "",
    reasoning_steps: Optional[List[Dict[str, Any]]] = None,
    engine_requested: str = "",
    engine_served: str = "",
    skipped_reasons: Optional[List[Any]] = None,
    max_claims: int = 60,
    created_at: Optional[float] = None,
    refusal_reason: str = "",
) -> Dict[str, Any]:
    """Turn a synthesized answer and its sources into an evidence packet."""
    created = float(created_at if created_at is not None else time.time())
    usable = _usable_sources(sources)
    if refusal_reason or not usable:
        return build_refusal_packet(
            query=query, reason=refusal_reason or "no_sources",
            sources=sources, scope=scope, provider=provider, model=model,
            reasoning_steps=reasoning_steps, engine_requested=engine_requested,
            engine_served=engine_served, skipped_reasons=skipped_reasons,
            max_claims=max_claims, created_at=created,
        )

    raw_claims = split_claims(answer, max_claims=max_claims)
    if not raw_claims:
        return build_refusal_packet(
            query=query, reason="no_claims", sources=sources, scope=scope,
            provider=provider, model=model, reasoning_steps=reasoning_steps,
            engine_requested=engine_requested, engine_served=engine_served,
            skipped_reasons=skipped_reasons, max_claims=max_claims,
            created_at=created,
        )

    packet_id = _id("pkt")
    claims: List[Dict[str, Any]] = []
    for idx, raw_claim in enumerate(raw_claims):
        evaluated = evaluate_claim(raw_claim, sources)
        evaluated["index"] = idx
        evaluated["id"] = f"clm_{packet_id[4:]}_{idx}"
        receipt = evaluated.get("receipt")
        if receipt is not None:
            receipt["id"] = f"rcpt_{packet_id[4:]}_{idx}"
        claims.append(evaluated)

    counts = {
        "claims": len(claims),
        "verified": sum(1 for c in claims if c["status"] == "verified"),
        "partial": sum(1 for c in claims if c["status"] == "partial"),
        "unsupported": sum(1 for c in claims if c["status"] == "unsupported"),
    }
    supported = counts["verified"] + counts["partial"]
    disagreements = [
        c for c in claims if c.get("receipt") and c["receipt"].get("disagreements")
    ]

    # First-class refusal: no claim could be tied to any source.
    if supported == 0:
        return build_refusal_packet(
            query=query, reason="no_supported_claims", sources=sources,
            claims=claims, scope=scope, provider=provider, model=model,
            reasoning_steps=reasoning_steps, engine_requested=engine_requested,
            engine_served=engine_served, skipped_reasons=skipped_reasons,
            max_claims=max_claims, created_at=created,
        )

    if disagreements:
        status = "contradicted"
    elif counts["verified"] == counts["claims"] and counts["unsupported"] == 0:
        status = "verified"
    else:
        status = "partial"

    packet: Dict[str, Any] = {
        "schema": RECEIPTS_SCHEMA,
        "id": packet_id,
        "query": query,
        "answer": answer.strip(),
        "status": status,
        "scope": scope,
        "claims": claims,
        "sources": sources,
        "refusal": None,
        "reasoning_steps": reasoning_steps or [],
        "provider": provider,
        "model": model,
        "engine_requested": engine_requested,
        "engine_served": engine_served,
        "skipped_reasons": skipped_reasons or [],
        "counts": counts,
        "has_disagreements": bool(disagreements),
        "created_at": created,
        "latency_ms": 0.0,
        "ledger_seq": None,
        "disclaimer": PACKET_DISCLAIMER,
        "max_claims": max_claims,
    }
    return finalize_packet(packet)


def packet_summary(packet: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": packet.get("id", ""),
        "query": packet.get("query", ""),
        "answer": packet.get("answer", ""),
        "status": packet.get("status", ""),
        "scope": packet.get("scope", "web"),
        "provider": packet.get("provider", ""),
        "model": packet.get("model", ""),
        "counts": packet.get("counts", {}),
        "has_disagreements": packet.get("has_disagreements", False),
        "created_at": packet.get("created_at"),
        "packet_hash": packet.get("packet_hash", ""),
        "ledger_seq": packet.get("ledger_seq"),
    }
