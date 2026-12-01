"""Live web monitoring: durable rules, diffs and proactive alerts.

A rule is a subscription to a URL, a topic or a social query. An in-process
scheduler claims due rules from SQLite, checks them, diffs the observation and
publishes a ``watch.changed`` event that MCP clients can stream.

The package is transport-free. The CLI and the server lifespan are thin
adapters over :class:`~jiro.watch.manager.WatchManager`.
"""

from __future__ import annotations

from jiro.watch.config import WatchConfig
from jiro.watch.errors import (
    WatchConflict,
    WatchError,
    WatchNotFound,
    WatchUnavailable,
    WatchValidationError,
)
from jiro.watch.manager import WatchManager, condition_matches, parse_duration
from jiro.watch.rules import WatchRepository
from jiro.watch.types import (
    CheckStatus,
    WatchCheck,
    WatchEvent,
    WatchEventType,
    WatchKind,
    WatchRule,
    new_check_id,
    new_rule_id,
)

__all__ = [
    "CheckStatus",
    "WatchCheck",
    "WatchConfig",
    "WatchConflict",
    "WatchError",
    "WatchEvent",
    "WatchEventType",
    "WatchKind",
    "WatchManager",
    "WatchNotFound",
    "WatchRepository",
    "WatchRule",
    "WatchUnavailable",
    "WatchValidationError",
    "condition_matches",
    "new_check_id",
    "new_rule_id",
    "parse_duration",
]
