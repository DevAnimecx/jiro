"""Pure domain types for research threads.

No transport, no database and no network imports live here. The manager, the
repository and every adapter depend on this module, never the other way around.

Timestamps follow the rest of Jiro: epoch seconds as ``float``. ISO-8601 is a
boundary concern, produced by :func:`to_iso`.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional, Sequence

_ISO_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def new_thread_id() -> str:
    """Opaque thread identifier. Prefixed so a log line is self-describing."""
    return "thr_" + uuid.uuid4().hex[:16]


def new_node_id() -> str:
    """Opaque subtask identifier."""
    return "nod_" + uuid.uuid4().hex[:12]


def new_steering_id() -> str:
    """Opaque steering-instruction identifier."""
    return "str_" + uuid.uuid4().hex[:12]


def to_iso(ts: Optional[float]) -> Optional[str]:
    """Format an epoch timestamp for a response boundary."""
    if ts is None:
        return None
    return time.strftime(_ISO_FORMAT, time.gmtime(ts))


class ThreadState(str, Enum):
    """Thread lifecycle.

    ``paused`` is deliberately not terminal: a paused thread keeps its plan and
    completed nodes and can be resumed. ``cancelled`` is terminal.
    """

    QUEUED = "queued"
    PLANNING = "planning"
    EXECUTING = "executing"
    VALIDATING = "validating"
    SYNTHESIZING = "synthesizing"
    COMPLETED = "completed"
    PAUSED = "paused"
    CANCELLED = "cancelled"
    FAILED = "failed"

    @property
    def is_terminal(self) -> bool:
        return self in TERMINAL_STATES

    @property
    def is_active(self) -> bool:
        return self in ACTIVE_STATES

    @property
    def is_resumable(self) -> bool:
        return self in RESUMABLE_STATES


#: No transition may leave this set.
TERMINAL_STATES = frozenset({
    ThreadState.COMPLETED, ThreadState.CANCELLED, ThreadState.FAILED,
})

#: States in which a process may legitimately be driving the thread.
ACTIVE_STATES = frozenset({
    ThreadState.QUEUED, ThreadState.PLANNING, ThreadState.EXECUTING,
    ThreadState.VALIDATING, ThreadState.SYNTHESIZING,
})

#: States from which ``resume`` may start work again.
RESUMABLE_STATES = frozenset({ThreadState.QUEUED, ThreadState.PAUSED})


class NodeKind(str, Enum):
    """What a subtask does."""

    QUERY = "query"
    FETCH = "fetch"


class NodeStatus(str, Enum):
    """Per-subtask progress.

    ``skipped`` is distinct from ``failed``: a node skipped by a steer or a
    budget is not an error and must not make the result look broken.
    """

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"

    @property
    def is_terminal(self) -> bool:
        return self in (NodeStatus.DONE, NodeStatus.FAILED, NodeStatus.SKIPPED)


class SteeringAction(str, Enum):
    """The normalised intent of a mid-flight instruction."""

    AUTO = "auto"
    ADD_SOURCE = "add_source"
    ADD_QUERY = "add_query"
    NARROW = "narrow"
    STOP = "stop"
    PAUSE = "pause"
    CANCEL = "cancel"
    NOTE = "note"


@dataclass(frozen=True)
class ThreadNode:
    """One subtask in a thread's DAG.

    A query node carries the text to search; a fetch node carries the URL to
    read. ``result`` is whatever the adapter returned, already JSON-safe.
    """

    id: str
    thread_id: str
    kind: NodeKind
    ordinal: int
    status: NodeStatus
    text: str
    payload: Dict[str, Any] = field(default_factory=dict)
    result: Optional[Dict[str, Any]] = None
    attempts: int = 0
    error: Optional[str] = None
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "thread_id": self.thread_id,
            "kind": self.kind.value,
            "ordinal": self.ordinal,
            "status": self.status.value,
            "text": self.text,
            "payload": self.payload,
            "result": self.result,
            "attempts": self.attempts,
            "error": self.error,
            "created_at": to_iso(self.created_at),
            "updated_at": to_iso(self.updated_at),
        }


@dataclass(frozen=True)
class SteeringRecord:
    """One instruction received while a thread was in flight."""

    id: str
    thread_id: str
    instruction: str
    action: SteeringAction
    applied: bool
    created_at: float
    value: str = ""
    applied_at: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "thread_id": self.thread_id,
            "instruction": self.instruction,
            "action": self.action.value,
            "value": self.value,
            "applied": self.applied,
            "created_at": to_iso(self.created_at),
            "applied_at": to_iso(self.applied_at),
        }


@dataclass(frozen=True)
class ThreadRecord:
    """A durable thread row."""

    id: str
    owner_key_id: Optional[str]
    question: str
    request: Dict[str, Any]
    state: ThreadState
    stage: str
    plan: Optional[Dict[str, Any]] = None
    result: Optional[Dict[str, Any]] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    token_budget: int = 20_000
    tokens_used: int = 0
    runtime_task_id: Optional[str] = None
    resume_on_start: bool = False
    pause_requested: bool = False
    cancel_requested: bool = False
    stop_requested: bool = False
    lease_owner: Optional[str] = None
    lease_expires_at: Optional[float] = None
    created_at: float = 0.0
    updated_at: float = 0.0
    started_at: Optional[float] = None
    completed_at: Optional[float] = None

    @property
    def is_terminal(self) -> bool:
        return self.state.is_terminal

    def lease_is_live(self, now: Optional[float] = None) -> bool:
        if self.lease_expires_at is None:
            return False
        return self.lease_expires_at > (now if now is not None else time.time())

    def progress(self, nodes: Sequence[ThreadNode] = ()) -> Dict[str, Any]:
        """Bounded progress view. Percent is derived, never stored."""
        total = len(nodes)
        done = sum(1 for n in nodes if n.status == NodeStatus.DONE)
        failed = sum(1 for n in nodes if n.status == NodeStatus.FAILED)
        skipped = sum(1 for n in nodes if n.status == NodeStatus.SKIPPED)
        pending = total - done - failed - skipped
        return {
            "nodes_total": total,
            "nodes_done": done,
            "nodes_failed": failed,
            "nodes_skipped": skipped,
            "nodes_pending": pending,
            "percent": round(100.0 * (done + failed + skipped) / total, 1)
            if total else 0.0,
        }

    def to_status(self, nodes: Sequence[ThreadNode] = ()) -> Dict[str, Any]:
        """Public status. Omits lease identity, which is worker-internal."""
        return {
            "thread_id": self.id,
            "question": self.question,
            "state": self.state.value,
            "stage": self.stage,
            "progress": self.progress(nodes),
            "tokens": {
                "budget": self.token_budget,
                "used": self.tokens_used,
                "remaining": max(0, self.token_budget - self.tokens_used),
            },
            "result_status": (self.result or {}).get("result_status"),
            "error": (
                {"code": self.error_code, "message": self.error_message}
                if self.error_code else None
            ),
            "runtime_task_id": self.runtime_task_id,
            "created_at": to_iso(self.created_at),
            "updated_at": to_iso(self.updated_at),
            "started_at": to_iso(self.started_at),
            "completed_at": to_iso(self.completed_at),
        }

    def to_result(self, nodes: Sequence[ThreadNode] = ()) -> Dict[str, Any]:
        """Status plus the synthesised answer, when one exists."""
        payload = self.to_status(nodes)
        payload["result"] = self.result
        return payload


__all__ = [
    "ACTIVE_STATES",
    "NodeKind",
    "NodeStatus",
    "RESUMABLE_STATES",
    "SteeringAction",
    "SteeringRecord",
    "TERMINAL_STATES",
    "ThreadNode",
    "ThreadRecord",
    "ThreadState",
    "new_node_id",
    "new_steering_id",
    "new_thread_id",
    "to_iso",
]
