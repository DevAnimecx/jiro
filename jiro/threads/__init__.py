"""Persistent, steerable research threads.

A thread is a durable unit of research work: it has a plan, a DAG of subtasks,
partial results, and a lifecycle that survives a process restart. It is
deliberately not an in-memory job queue -- every state transition is a committed
SQLite row, and a lease is the only thing that lets a process drive one.

The package is transport-free. The CLI, REST router and MCP server are thin
adapters over :class:`~jiro.threads.manager.ThreadManager`.
"""

from __future__ import annotations

from jiro.threads.config import ThreadConfig
from jiro.threads.errors import (
    ThreadCancelled,
    ThreadConflict,
    ThreadError,
    ThreadNotFound,
    ThreadPaused,
    ThreadUnavailable,
    ThreadValidationError,
)
from jiro.threads.manager import ThreadManager
from jiro.threads.state import ThreadRepository
from jiro.threads.types import (
    NodeKind,
    NodeStatus,
    SteeringAction,
    ThreadNode,
    ThreadRecord,
    ThreadState,
    new_node_id,
    new_steering_id,
    new_thread_id,
)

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
