"""SQLite-backed state for research threads.

The thread row is the durable checkpoint; the node rows are the DAG. Every
mutation is committed before the manager proceeds, so a hard kill loses at most
the work in flight, never the plan or the results already collected.

Ownership is part of every query. A repository method that cannot be scoped by
``owner_key_id`` does not exist, which turns forgetting the filter into a
``TypeError`` rather than a cross-tenant read.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional, Sequence

from jiro.db import Database
from jiro.threads.types import (
    NodeKind,
    NodeStatus,
    SteeringAction,
    SteeringRecord,
    ThreadNode,
    ThreadRecord,
    ThreadState,
)

REQUIRED_TABLES = ["research_threads", "research_thread_nodes",
                   "research_thread_steering"]

_THREAD_COLUMNS = (
    "id, owner_key_id, question, request, state, stage, plan, result,"
    " error_code, error_message, token_budget, tokens_used, runtime_task_id,"
    " resume_on_start, pause_requested, cancel_requested, stop_requested,"
    " lease_owner, lease_expires_at, created_at, updated_at, started_at,"
    " completed_at"
)

#: Columns a caller may change. Anything else is a programming error, not input.
_UPDATABLE = frozenset({
    "state", "stage", "plan", "result", "error_code", "error_message",
    "token_budget", "tokens_used", "runtime_task_id", "resume_on_start",
    "pause_requested", "cancel_requested", "stop_requested", "lease_owner",
    "lease_expires_at", "started_at", "completed_at", "updated_at",
})

_NODE_UPDATABLE = frozenset({
    "status", "result", "attempts", "error", "payload", "text", "updated_at",
})

_JSON_COLUMNS = frozenset({"request", "plan", "result", "payload"})


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _loads(raw: Optional[str], default: Any = None) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _thread(row: Dict[str, Any]) -> ThreadRecord:
    return ThreadRecord(
        id=row["id"],
        owner_key_id=row.get("owner_key_id"),
        question=row["question"],
        request=_loads(row.get("request"), {}),
        state=ThreadState(row["state"]),
        stage=row.get("stage") or "",
        plan=_loads(row.get("plan")),
        result=_loads(row.get("result")),
        error_code=row.get("error_code"),
        error_message=row.get("error_message"),
        token_budget=int(row.get("token_budget") or 0),
        tokens_used=int(row.get("tokens_used") or 0),
        runtime_task_id=row.get("runtime_task_id"),
        resume_on_start=bool(row.get("resume_on_start")),
        pause_requested=bool(row.get("pause_requested")),
        cancel_requested=bool(row.get("cancel_requested")),
        stop_requested=bool(row.get("stop_requested")),
        lease_owner=row.get("lease_owner"),
        lease_expires_at=row.get("lease_expires_at"),
        created_at=float(row.get("created_at") or 0.0),
        updated_at=float(row.get("updated_at") or 0.0),
        started_at=row.get("started_at"),
        completed_at=row.get("completed_at"),
    )


def _node(row: Dict[str, Any]) -> ThreadNode:
    return ThreadNode(
        id=row["id"],
        thread_id=row["thread_id"],
        kind=NodeKind(row["kind"]),
        ordinal=int(row.get("ordinal") or 0),
        status=NodeStatus(row["status"]),
        text=row.get("text") or "",
        payload=_loads(row.get("payload"), {}),
        result=_loads(row.get("result")),
        attempts=int(row.get("attempts") or 0),
        error=row.get("error"),
        created_at=float(row.get("created_at") or 0.0),
        updated_at=float(row.get("updated_at") or 0.0),
    )


def _steering(row: Dict[str, Any]) -> SteeringRecord:
    return SteeringRecord(
        id=row["id"],
        thread_id=row["thread_id"],
        instruction=row["instruction"],
        action=SteeringAction(row["action"]),
        applied=bool(row.get("applied")),
        created_at=float(row.get("created_at") or 0.0),
        value=row.get("value") or "",
        applied_at=row.get("applied_at"),
    )


class ThreadRepository:
    """Durable storage for threads, subtasks and steering instructions."""

    def __init__(self, db: Database, *, clock: Any = time.time) -> None:
        self._db = db
        self._clock = clock

    async def verify_schema(self) -> None:
        await self._db.verify_schema(REQUIRED_TABLES)

    # ------------------------------------------------------------- threads

    async def create(self, record: ThreadRecord) -> ThreadRecord:
        await self._db.execute(
            "INSERT INTO research_threads ("
            "id, owner_key_id, question, request, state, stage, plan, result,"
            " error_code, error_message, token_budget, tokens_used,"
            " runtime_task_id, resume_on_start, pause_requested,"
            " cancel_requested, stop_requested, lease_owner, lease_expires_at,"
            " created_at, updated_at, started_at, completed_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?)",
            (
                record.id, record.owner_key_id, record.question,
                _dumps(record.request), record.state.value, record.stage,
                _dumps(record.plan) if record.plan is not None else None,
                _dumps(record.result) if record.result is not None else None,
                record.error_code, record.error_message, record.token_budget,
                record.tokens_used, record.runtime_task_id,
                int(record.resume_on_start), int(record.pause_requested),
                int(record.cancel_requested), int(record.stop_requested),
                record.lease_owner, record.lease_expires_at,
                record.created_at, record.updated_at, record.started_at,
                record.completed_at,
            ),
        )
        stored = await self.get(record.id, owner_key_id=record.owner_key_id)
        if stored is None:  # pragma: no cover - insert always lands
            raise RuntimeError("thread vanished after insert")
        return stored

    async def get(self, thread_id: str, *,
                  owner_key_id: Optional[str]) -> Optional[ThreadRecord]:
        row = await self._db.fetchone(
            f"SELECT {_THREAD_COLUMNS} FROM research_threads"
            " WHERE id = ? AND owner_key_id IS ?",
            (thread_id, owner_key_id),
        )
        return _thread(row) if row else None

    async def list_threads(
        self, *, owner_key_id: Optional[str], states: Sequence[ThreadState] = (),
        limit: int = 50,
    ) -> List[ThreadRecord]:
        bound = max(1, min(int(limit), 200))
        if states:
            placeholders = ",".join("?" for _ in states)
            rows = await self._db.fetchall(
                f"SELECT {_THREAD_COLUMNS} FROM research_threads"
                f" WHERE owner_key_id IS ? AND state IN ({placeholders})"
                " ORDER BY created_at DESC LIMIT ?",
                (owner_key_id, *[s.value for s in states], bound),
            )
        else:
            rows = await self._db.fetchall(
                f"SELECT {_THREAD_COLUMNS} FROM research_threads"
                " WHERE owner_key_id IS ?"
                " ORDER BY created_at DESC LIMIT ?",
                (owner_key_id, bound),
            )
        return [_thread(row) for row in rows]

    async def update(
        self, thread_id: str, *, owner_key_id: Optional[str], **fields: Any
    ) -> Optional[ThreadRecord]:
        unknown = set(fields) - _UPDATABLE
        if unknown:
            raise ValueError(f"cannot update thread column(s): {sorted(unknown)}")
        if not fields:
            return await self.get(thread_id, owner_key_id=owner_key_id)
        fields.setdefault("updated_at", self._clock())
        sets: List[str] = []
        params: List[Any] = []
        for name, value in fields.items():
            sets.append(f"{name} = ?")
            if name in _JSON_COLUMNS:
                params.append(_dumps(value) if value is not None else None)
            elif name == "state" and isinstance(value, ThreadState):
                params.append(value.value)
            elif isinstance(value, bool):
                params.append(int(value))
            else:
                params.append(value)
        params.extend([thread_id, owner_key_id])
        await self._db.execute(
            f"UPDATE research_threads SET {', '.join(sets)}"
            " WHERE id = ? AND owner_key_id IS ?",
            tuple(params),
        )
        return await self.get(thread_id, owner_key_id=owner_key_id)

    async def claim(
        self, thread_id: str, *, owner_key_id: Optional[str], lease_owner: str,
        ttl: float, now: Optional[float] = None,
    ) -> bool:
        """Atomically take the lease. Returns False if someone else holds it.

        The state check makes a claim on a completed thread fail rather than
        resurrect it. The lease check is what prevents two processes from
        driving the same thread after a restart.
        """
        at = self._clock() if now is None else now
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                "UPDATE research_threads"
                " SET lease_owner = ?, lease_expires_at = ?, updated_at = ?"
                " WHERE id = ? AND owner_key_id IS ?"
                "   AND state NOT IN ('completed', 'cancelled', 'failed')"
                "   AND (lease_expires_at IS NULL OR lease_expires_at < ?)",
                (lease_owner, at + ttl, at, thread_id, owner_key_id, at),
            )
            claimed = cursor.rowcount > 0
            await cursor.close()
        return claimed

    async def renew(
        self, thread_id: str, *, lease_owner: str, ttl: float,
        now: Optional[float] = None,
    ) -> bool:
        at = self._clock() if now is None else now
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                "UPDATE research_threads SET lease_expires_at = ?"
                " WHERE id = ? AND lease_owner = ?",
                (at + ttl, thread_id, lease_owner),
            )
            renewed = cursor.rowcount > 0
            await cursor.close()
        return renewed

    async def release(self, thread_id: str, *, lease_owner: str) -> None:
        await self._db.execute(
            "UPDATE research_threads"
            " SET lease_owner = NULL, lease_expires_at = NULL"
            " WHERE id = ? AND lease_owner = ?",
            (thread_id, lease_owner),
        )

    async def clear_foreign_leases(self, *, prefix: str) -> int:
        """Drop leases held by another process instance.

        Called once at startup, under the documented single-writer assumption:
        a lease whose owner is not this process cannot still be alive after a
        restart. A multi-process deployment must disable
        ``threads.assume_exclusive_on_start``.
        """
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                "UPDATE research_threads"
                " SET lease_owner = NULL, lease_expires_at = NULL"
                " WHERE state NOT IN ('completed', 'cancelled', 'failed')"
                "   AND lease_owner IS NOT NULL AND lease_owner NOT LIKE ?",
                (prefix + "%",),
            )
            count = cursor.rowcount if cursor.rowcount > 0 else 0
            await cursor.close()
        return count

    async def resumable(
        self, *, now: Optional[float] = None, limit: int = 50,
        include_paused: bool = True,
    ) -> List[ThreadRecord]:
        """Threads that are not terminal and may need a driver.

        A paused thread is included only when the caller asks for it *and* the
        thread opted into auto-resume, so a deliberate pause does not silently
        restart after a deploy. The periodic sweep excludes paused threads; the
        startup pass includes them.
        """
        rows = await self._db.fetchall(
            f"SELECT {_THREAD_COLUMNS} FROM research_threads"
            " WHERE state IN ('queued', 'planning', 'executing', 'validating',"
            "                 'synthesizing', 'paused')"
            "   AND (state <> 'paused' OR (? AND resume_on_start = 1))"
            " ORDER BY updated_at ASC LIMIT ?",
            (int(include_paused), max(1, min(int(limit), 200))),
        )
        return [_thread(row) for row in rows]

    # --------------------------------------------------------------- nodes

    async def add_node(
        self, node: ThreadNode, *, owner_key_id: Optional[str]
    ) -> ThreadNode:
        await self._db.execute(
            "INSERT INTO research_thread_nodes ("
            "id, thread_id, kind, ordinal, status, text, payload, result,"
            " attempts, error, created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                node.id, node.thread_id, node.kind.value, node.ordinal,
                node.status.value, node.text, _dumps(node.payload),
                _dumps(node.result) if node.result is not None else None,
                node.attempts, node.error, node.created_at, node.updated_at,
            ),
        )
        stored = await self.get_node(node.id, owner_key_id=owner_key_id)
        return stored or node

    async def get_node(
        self, node_id: str, *, owner_key_id: Optional[str]
    ) -> Optional[ThreadNode]:
        row = await self._db.fetchone(
            "SELECT n.* FROM research_thread_nodes n"
            " JOIN research_threads t ON t.id = n.thread_id"
            " WHERE n.id = ? AND t.owner_key_id IS ?",
            (node_id, owner_key_id),
        )
        return _node(row) if row else None

    async def list_nodes(
        self, thread_id: str, *, owner_key_id: Optional[str],
        kind: Optional[NodeKind] = None,
        status: Optional[NodeStatus] = None,
    ) -> List[ThreadNode]:
        clauses = ["n.thread_id = ?", "t.owner_key_id IS ?"]
        params: List[Any] = [thread_id, owner_key_id]
        if kind is not None:
            clauses.append("n.kind = ?")
            params.append(kind.value)
        if status is not None:
            clauses.append("n.status = ?")
            params.append(status.value)
        rows = await self._db.fetchall(
            "SELECT n.* FROM research_thread_nodes n"
            " JOIN research_threads t ON t.id = n.thread_id"
            f" WHERE {' AND '.join(clauses)}"
            " ORDER BY n.ordinal ASC, n.created_at ASC",
            tuple(params),
        )
        return [_node(row) for row in rows]

    async def update_node(
        self, node_id: str, *, owner_key_id: Optional[str], **fields: Any
    ) -> Optional[ThreadNode]:
        unknown = set(fields) - _NODE_UPDATABLE
        if unknown:
            raise ValueError(f"cannot update node column(s): {sorted(unknown)}")
        if not fields:
            return await self.get_node(node_id, owner_key_id=owner_key_id)
        fields.setdefault("updated_at", self._clock())
        sets: List[str] = []
        params: List[Any] = []
        for name, value in fields.items():
            sets.append(f"{name} = ?")
            if name in _JSON_COLUMNS:
                params.append(_dumps(value) if value is not None else None)
            elif name == "status" and isinstance(value, NodeStatus):
                params.append(value.value)
            else:
                params.append(value)
        params.extend([node_id, owner_key_id])
        await self._db.execute(
            "UPDATE research_thread_nodes SET " + ", ".join(sets)
            + " WHERE id = ? AND thread_id IN"
            " (SELECT id FROM research_threads WHERE owner_key_id IS ?)",
            tuple(params),
        )
        return await self.get_node(node_id, owner_key_id=owner_key_id)

    async def skip_unfinished_nodes(
        self, thread_id: str, *, owner_key_id: Optional[str]
    ) -> int:
        """Mark every pending/running node skipped. Used on stop and cancel."""
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                "UPDATE research_thread_nodes SET status = 'skipped',"
                " updated_at = ?"
                " WHERE thread_id = ? AND status IN ('pending', 'running')"
                "   AND thread_id IN"
                "   (SELECT id FROM research_threads WHERE owner_key_id IS ?)",
                (self._clock(), thread_id, owner_key_id),
            )
            count = cursor.rowcount if cursor.rowcount > 0 else 0
            await cursor.close()
        return count

    async def node_counts(
        self, thread_id: str, *, owner_key_id: Optional[str]
    ) -> Dict[str, int]:
        rows = await self._db.fetchall(
            "SELECT n.status AS status, COUNT(*) AS n"
            " FROM research_thread_nodes n"
            " JOIN research_threads t ON t.id = n.thread_id"
            " WHERE n.thread_id = ? AND t.owner_key_id IS ?"
            " GROUP BY n.status",
            (thread_id, owner_key_id),
        )
        return {row["status"]: int(row["n"]) for row in rows}

    # ------------------------------------------------------------ steering

    async def add_steering(self, record: SteeringRecord) -> SteeringRecord:
        await self._db.execute(
            "INSERT INTO research_thread_steering ("
            "id, thread_id, instruction, action, value, applied, created_at,"
            " applied_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record.id, record.thread_id, record.instruction,
                record.action.value, record.value, int(record.applied),
                record.created_at, record.applied_at,
            ),
        )
        return record

    async def pending_steering(
        self, thread_id: str, *, owner_key_id: Optional[str]
    ) -> List[SteeringRecord]:
        rows = await self._db.fetchall(
            "SELECT s.* FROM research_thread_steering s"
            " JOIN research_threads t ON t.id = s.thread_id"
            " WHERE s.thread_id = ? AND t.owner_key_id IS ? AND s.applied = 0"
            " ORDER BY s.created_at ASC",
            (thread_id, owner_key_id),
        )
        return [_steering(row) for row in rows]

    async def mark_steering_applied(
        self, ids: Sequence[str], *, now: Optional[float] = None
    ) -> int:
        if not ids:
            return 0
        at = self._clock() if now is None else now
        placeholders = ",".join("?" for _ in ids)
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                f"UPDATE research_thread_steering SET applied = 1, applied_at = ?"
                f" WHERE id IN ({placeholders}) AND applied = 0",
                (at, *ids),
            )
            count = cursor.rowcount if cursor.rowcount > 0 else 0
            await cursor.close()
        return count

    async def list_steering(
        self, thread_id: str, *, owner_key_id: Optional[str], limit: int = 50
    ) -> List[SteeringRecord]:
        rows = await self._db.fetchall(
            "SELECT s.* FROM research_thread_steering s"
            " JOIN research_threads t ON t.id = s.thread_id"
            " WHERE s.thread_id = ? AND t.owner_key_id IS ?"
            " ORDER BY s.created_at DESC LIMIT ?",
            (thread_id, owner_key_id, max(1, min(int(limit), 200))),
        )
        return [_steering(row) for row in rows]

    async def count_pending_steering(
        self, thread_id: str, *, owner_key_id: Optional[str]
    ) -> int:
        row = await self._db.fetchone(
            "SELECT COUNT(*) AS n FROM research_thread_steering s"
            " JOIN research_threads t ON t.id = s.thread_id"
            " WHERE s.thread_id = ? AND t.owner_key_id IS ? AND s.applied = 0",
            (thread_id, owner_key_id),
        )
        return int(row["n"]) if row else 0


__all__ = ["REQUIRED_TABLES", "ThreadRepository"]
