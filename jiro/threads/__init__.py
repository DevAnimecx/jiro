"""Persistent, steerable research threads.

A thread is a durable unit of research work: it has a plan, a DAG of subtasks,
partial results, and a lifecycle that survives a process restart. It is
deliberately not an in-memory job queue -- every state transition is a committed
SQLite row, and a lease is the only thing that lets a process drive one.

The package is transport-free. The CLI, REST router and MCP server are thin
adapters over :class:`~jiro.threads.manager.ThreadManager`.
"""

from __future__ import annotations

from jiro._lazy import lazy_exports

_CFG = "jiro.threads.config"
_ERR = "jiro.threads.errors"
_MANAGER = "jiro.threads.manager"
_STATE = "jiro.threads.state"
_TYPES = "jiro.threads.types"

lazy_exports(globals(), {
    "ThreadConfig": _CFG,
    "ThreadCancelled": _ERR,
    "ThreadConflict": _ERR,
    "ThreadError": _ERR,
    "ThreadNotFound": _ERR,
    "ThreadPaused": _ERR,
    "ThreadUnavailable": _ERR,
    "ThreadValidationError": _ERR,
    "ThreadManager": _MANAGER,
    "ThreadRepository": _STATE,
    "NodeKind": _TYPES,
    "NodeStatus": _TYPES,
    "SteeringAction": _TYPES,
    "ThreadNode": _TYPES,
    "ThreadRecord": _TYPES,
    "ThreadState": _TYPES,
    "new_node_id": _TYPES,
    "new_steering_id": _TYPES,
    "new_thread_id": _TYPES,
})

__all__ = [
    "NodeKind",
    "NodeStatus",
    "SteeringAction",
    "ThreadCancelled",
    "ThreadConfig",
    "ThreadConflict",
    "ThreadError",
    "ThreadManager",
    "ThreadNode",
    "ThreadNotFound",
    "ThreadPaused",
    "ThreadRecord",
    "ThreadRepository",
    "ThreadState",
    "ThreadUnavailable",
    "ThreadValidationError",
    "new_node_id",
    "new_steering_id",
    "new_thread_id",
]
