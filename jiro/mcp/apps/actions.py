"""UI-initiated dashboard actions.

A button in the dashboard is not a separate code path. It calls the same
``dashboard`` MCP tool with a different ``action``, and this module executes it
against the same managers, owner namespace and audit chain as a direct tool
call. A test asserts that every action named in ``template.json`` is handled
here.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, Optional

from .dashboard import snapshot

AuditSink = Callable[[str, str, str, Dict[str, Any]], None]

ACTIONS = ("data", "kill_thread", "add_watch", "run_benchmark")


def _audit(
    server: Any,
    action: str,
    target: str,
    result: str,
    details: Optional[Dict[str, Any]] = None,
    sink: Optional[AuditSink] = None,
) -> None:
    if sink is not None:
        sink(action, target, result, details or {})
        return
    try:
        from jiro.audit_chain import get_audit_chain

        get_audit_chain(getattr(server, "settings", None)).append(
            event_type="mcp_app",
            actor="mcp-app",
            action=action,
            target=target,
            result=result,
            details=details or {},
        )
    except Exception:
        # Auditing must not turn a working button into a failed button. The
        # chain logs its own failures.
        return


async def kill_thread(server: Any, thread_id: str) -> Dict[str, Any]:
    manager = getattr(server, "threads", None)
    if manager is None:
        raise ValueError("research threads are disabled on this server")
    if not thread_id:
        raise ValueError("thread_id is required")
    owner = getattr(server, "task_owner", "mcp")
    await manager.cancel(thread_id, owner_key_id=owner)
    status = await manager.status(thread_id, owner_key_id=owner)
    return {"thread_id": thread_id, "thread": status}


async def add_watch(
    server: Any,
    target: str,
    *,
    kind: str = "",
    interval_seconds: int = 3600,
) -> Dict[str, Any]:
    manager = getattr(server, "watch", None)
    if manager is None:
        raise ValueError("watch is disabled on this server")
    if not target:
        raise ValueError("a URL or topic is required")
    resolved = kind or ("url" if target.startswith(("http://", "https://")) else "topic")
    rule = await manager.create(
        resolved,
        target,
        owner_key_id=getattr(server, "task_owner", "mcp"),
        interval_seconds=max(60, int(interval_seconds or 3600)),
        alert="mcp",
    )
    payload = rule.to_dict() if hasattr(rule, "to_dict") else {"id": str(rule)}
    return {"watch": payload}


async def run_benchmark(server: Any) -> Dict[str, Any]:
    """A no-network status benchmark.

    The full query benchmark is ``jiro bench``. This one times the cheap engine
    instantiation check so the dashboard has something real to show without
    issuing a search.
    """
    orchestrator = getattr(server, "orchestrator", None)
    if orchestrator is None:
        return {
            "status": "unavailable",
            "reason": "the orchestrator is not initialised",
        }
    samples = []
    for _ in range(3):
        started = time.perf_counter()
        try:
            await orchestrator.health_check(live=False)
        except Exception as exc:
            return {"status": "error", "error": str(exc)[:300]}
        samples.append((time.perf_counter() - started) * 1000)
    samples.sort()
    return {
        "status": "ok",
        "mode": "engine_instantiation",
        "rounds": len(samples),
        "p50_ms": round(samples[len(samples) // 2], 2),
        "max_ms": round(samples[-1], 2),
    }


async def handle_action(
    server: Any,
    action: str,
    arguments: Optional[Dict[str, Any]] = None,
    *,
    audit: Optional[AuditSink] = None,
) -> Dict[str, Any]:
    args = arguments or {}
    name = str(action or "data").strip().lower()
    if name == "data":
        return await snapshot(server)
    if name == "kill_thread":
        thread_id = str(args.get("thread_id") or "").strip()
        try:
            payload = await kill_thread(server, thread_id)
        except Exception as exc:
            _audit(server, name, thread_id, "error",
                   {"error": str(exc)[:300]}, audit)
            raise
        _audit(server, name, thread_id, "ok", {}, audit)
        return {"action": name, "deleted": True, **payload}
    if name == "add_watch":
        target = str(args.get("url") or args.get("target") or "").strip()
        try:
            payload = await add_watch(
                server,
                target,
                kind=str(args.get("kind") or ""),
                interval_seconds=int(args.get("interval_seconds") or 3600),
            )
        except Exception as exc:
            _audit(server, name, target, "error",
                   {"error": str(exc)[:300]}, audit)
            raise
        _audit(server, name, target, "ok", {}, audit)
        return {"action": name, **payload}
    if name == "run_benchmark":
        payload = await run_benchmark(server)
        _audit(server, name, "engines", payload.get("status", "ok"), {}, audit)
        return {"action": name, **payload}
    raise ValueError(
        f"unknown dashboard action {name!r}; choose from {', '.join(ACTIONS)}")


__all__ = [
    "ACTIONS",
    "AuditSink",
    "add_watch",
    "handle_action",
    "kill_thread",
    "run_benchmark",
]
