"""Typed errors for research threads.

The thread layer distinguishes four situations that a caller must handle
differently: a missing thread, a bad instruction, a thread that is already
running somewhere else, and a thread that stopped because it was asked to.
Collapsing them into one ``ThreadError`` would make the CLI print the wrong
advice and the MCP layer return the wrong status.
"""

from __future__ import annotations

from jiro.errors import JiroError


class ThreadError(JiroError):
    """Base class for thread failures."""

    code = "thread_error"
    status_code = 500


class ThreadNotFound(ThreadError):
    """No thread with that id exists for this owner."""

    code = "thread_not_found"
    status_code = 404


class ThreadValidationError(ThreadError, ValueError):
    """The request or instruction is malformed. Never retryable."""

    code = "thread_validation_error"
    status_code = 422


class ThreadUnavailable(ThreadError):
    """The thread layer is disabled or failed to initialise."""

    code = "thread_unavailable"
    status_code = 503


class ThreadConflict(ThreadError):
    """The thread is in a state that forbids the operation.

    Examples: steering a completed thread, resuming a running one, or trying to
    drive a thread whose lease is held by another process.
    """

    code = "thread_conflict"
    status_code = 409


class ThreadPaused(ThreadError):
    """Raised inside a run to unwind cleanly when a pause was requested.

    Internal control flow: the manager catches it, persists ``paused`` and
    releases the lease. It never escapes to a transport.
    """

    code = "thread_paused"
    status_code = 409


class ThreadCancelled(ThreadError):
    """Raised inside a run to unwind cleanly when cancellation was requested."""

    code = "thread_cancelled"
    status_code = 409


__all__ = [
    "ThreadCancelled",
    "ThreadConflict",
    "ThreadError",
    "ThreadNotFound",
    "ThreadPaused",
    "ThreadUnavailable",
    "ThreadValidationError",
]
