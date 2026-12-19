"""Snapshot builder for the MCP Apps dashboard.

The dashboard is one tool call and one HTML resource. This module gathers the
data the panel shows - engines, threads, cache and trust - from the running MCP
server. It reads only; mutations live in :mod:`jiro.mcp.apps.actions`.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Mapping

DASHBOARD_URI = "ui://jiro/dashboard.html"
MIME_TYPE = "text/html;profile=mcp-app"


def _engine_rows(info: Any, health: Any) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    health = health if isinstance(health, Mapping) else {}
    if isinstance(info, Mapping):
        items = [
            {"name": str(name), **(value if isinstance(value, Mapping) else {})}
            for name, value in info.items()
        ]
    elif isinstance(info, (list, tuple)):
        items = [item for item in info if isinstance(item, Mapping)]
    else:
        items = []
    for item in items:
        name = str(item.get("name") or item.get("engine") or "engine")
        state = health.get(name)
        state = state if isinstance(state, Mapping) else {}
        ok = bool(state.get("ok", item.get("ok", True)))
        rows.append({
            "name": name,
            "ok": ok,
            "detail": str(state.get("error") or item.get("error") or "")[:300],
            "requests": int(state.get("requests", item.get("requests", 0)) or 0),
        })
    return rows


async def engines(server: Any) -> List[Dict[str, Any]]:
    orchestrator = getattr(server, "orchestrator", None)
    if orchestrator is None:
        return []
    try:
        info = await orchestrator.engines_info()
        health = await orchestrator.health_check(live=False)
        return _engine_rows(info, health)
    except Exception:
        return []


async def threads(server: Any, *, limit: int = 3) -> List[Dict[str, Any]]:
    manager = getattr(server, "threads", None)
    if manager is None:
        return []
    try:
        records = await manager.list(
            owner_key_id=getattr(server, "task_owner", "mcp"), limit=limit)
    except Exception:
        return []
    rows: List[Dict[str, Any]] = []
    for record in records:
        if hasattr(record, "to_status"):
            rows.append(record.to_status())
        elif isinstance(record, Mapping):
            rows.append(dict(record))
    return rows[:limit]


def cache_stats(server: Any) -> Dict[str, Any]:
    cache = getattr(server, "cache", None)
    settings = getattr(server, "settings", None)
    hits = int(getattr(cache, "_hits", 0) or 0)
    misses = int(getattr(cache, "_misses", 0) or 0)
    total = hits + misses
    return {
        "enabled": bool(
            getattr(settings, "cache_type", "sqlite") != "memory") if settings else True,
        "type": str(getattr(settings, "cache_type", "sqlite")) if settings else "sqlite",
        "ttl_seconds": int(getattr(settings, "cache_ttl", 0) or 0) if settings else 0,
        "hits": hits,
        "misses": misses,
        "requests": total,
        "hit_rate": round(hits / total, 4) if total else 0.0,
    }


async def trust(server: Any, *, limit: int = 5) -> List[Dict[str, Any]]:
    db = getattr(server, "db", None)
    if db is None:
        return []
    try:
        from jiro.trust.graph import TrustEngine

        report = await TrustEngine(db).report(limit=limit, days=30)
        return [entry.to_dict() for entry in report.entries]
    except Exception:
        return []


async def receipts(server: Any, *, limit: int = 5) -> List[Dict[str, Any]]:
    """Recent evidence packets (0.6.3 Receipts) for the dashboard cards."""
    store = getattr(server, "receipts_store", None)
    if store is None:
        return []
    try:
        packets = await store.list_packets(limit=limit)
    except Exception:
        return []
    rows: List[Dict[str, Any]] = []
    for packet in packets:
        row = dict(packet)
        row["answer"] = str(row.get("answer") or "")[:240]
        rows.append(row)
    return rows


async def provenance(server: Any) -> Dict[str, Any]:
    """Ledger chain status for the dashboard."""
    ledger = getattr(server, "provenance", None)
    if ledger is None:
        return {"chain_valid": None, "ledger_entries": 0}
    try:
        chain = await ledger.verify_chain()
        return {
            "chain_valid": bool(chain.get("valid")),
            "ledger_entries": int(chain.get("entries", 0) or 0),
        }
    except Exception:
        return {"chain_valid": None, "ledger_entries": 0}


async def snapshot(server: Any) -> Dict[str, Any]:
    engine_rows = await engines(server)
    thread_rows = await threads(server)
    trust_rows = await trust(server)
    receipt_rows = await receipts(server)
    provenance_row = await provenance(server)
    try:
        from jiro import __version__

        version = __version__
    except Exception:  # pragma: no cover - packaged metadata missing
        version = ""
    return {
        "generated_at": time.time(),
        "version": version,
        "engines": engine_rows,
        "engine_count": len(engine_rows),
        "engines_ok": sum(1 for row in engine_rows if row.get("ok")),
        "threads": thread_rows,
        "thread_count": len(thread_rows),
        "cache": cache_stats(server),
        "trust": trust_rows,
        "receipts": receipt_rows,
        "receipt_count": len(receipt_rows),
        "provenance": provenance_row,
    }


def dashboard_html() -> str:
    """Read the packaged template, falling back to a clear error page."""
    from importlib import resources

    try:
        return resources.files("jiro.mcp.apps").joinpath(
            "dashboard.html").read_text(encoding="utf-8")
    except Exception:
        return (
            "<!doctype html><html><body><h1>Jiro dashboard</h1>"
            "<p>The dashboard template is missing from this installation.</p>"
            "</body></html>"
        )


def template() -> Dict[str, Any]:
    """The MCP Apps template declaration (see ``template.json``)."""
    import json
    from importlib import resources

    try:
        raw = resources.files("jiro.mcp.apps").joinpath(
            "template.json").read_text(encoding="utf-8")
        return json.loads(raw)
    except Exception:
        return {
            "name": "Jiro Dashboard",
            "uri": DASHBOARD_URI,
            "mimeType": MIME_TYPE,
            "actions": ["data", "kill_thread", "add_watch", "run_benchmark"],
        }


__all__ = [
    "DASHBOARD_URI",
    "MIME_TYPE",
    "cache_stats",
    "dashboard_html",
    "engines",
    "provenance",
    "receipts",
    "snapshot",
    "template",
    "threads",
    "trust",
]
