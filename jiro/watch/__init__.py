"""Live web monitoring: durable rules, diffs and proactive alerts.

A rule is a subscription to a URL, a topic or a social query. An in-process
scheduler claims due rules from SQLite, checks them, diffs the observation and
publishes a ``watch.changed`` event that MCP clients can stream.

The package is transport-free. The CLI and the server lifespan are thin
adapters over :class:`~jiro.watch.manager.WatchManager`.
"""

from __future__ import annotations

from jiro._lazy import lazy_exports

_CFG = "jiro.watch.config"
_ERR = "jiro.watch.errors"
_MANAGER = "jiro.watch.manager"
_RULES = "jiro.watch.rules"
_TYPES = "jiro.watch.types"

lazy_exports(globals(), {
    "WatchConfig": _CFG,
    "WatchConflict": _ERR,
    "WatchError": _ERR,
    "WatchNotFound": _ERR,
    "WatchUnavailable": _ERR,
    "WatchValidationError": _ERR,
    "WatchManager": _MANAGER,
    "condition_matches": _MANAGER,
    "parse_duration": _MANAGER,
    "WatchRepository": _RULES,
    "CheckStatus": _TYPES,
    "WatchCheck": _TYPES,
    "WatchEvent": _TYPES,
    "WatchEventType": _TYPES,
    "WatchKind": _TYPES,
    "WatchRule": _TYPES,
    "new_check_id": _TYPES,
    "new_rule_id": _TYPES,
})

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
