"""Errors raised by the watch subsystem."""

from __future__ import annotations

from typing import Any, Dict, Optional


class WatchError(Exception):
    """Base class for watch failures."""

    def __init__(
        self, message: str, *, details: Optional[Dict[str, Any]] = None
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        return {"error": self.message, "details": dict(self.details)}


class WatchNotFound(WatchError):
    """Unknown rule, or one owned by another caller."""


class WatchValidationError(WatchError):
    """The rule or instruction is malformed."""


class WatchConflict(WatchError):
    """The rule is paused, already running, or otherwise unavailable."""


class WatchUnavailable(WatchError):
    """The subsystem is disabled or a required adapter is missing."""


__all__ = [
    "WatchConflict",
    "WatchError",
    "WatchNotFound",
    "WatchUnavailable",
    "WatchValidationError",
]
