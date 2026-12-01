"""Domain types for live web monitoring.

A watch rule is deliberately small: a target, an interval and an alert. The
check history and the event stream are separate rows so a rule can be edited
without rewriting what was already observed.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional


class WatchKind(str, Enum):
    URL = "url"
    TOPIC = "topic"
    SOCIAL = "social"


class CheckStatus(str, Enum):
    BASELINE = "baseline"
    UNCHANGED = "unchanged"
    CHANGED = "changed"
    ERROR = "error"


class WatchEventType(str, Enum):
    """Event names published on the MCP events stream."""

    CHANGED = "watch.changed"
    ERROR = "watch.error"


def new_rule_id() -> str:
    return f"wat_{uuid.uuid4().hex[:16]}"


def new_check_id() -> str:
    return f"wch_{uuid.uuid4().hex[:16]}"


@dataclass(frozen=True)
class WatchRule:
    id: str
    owner_key_id: Optional[str]
    kind: WatchKind
    target: str
    platform: str = ""
    interval_seconds: float = 3600.0
    condition: str = "changed"
    alert: str = "mcp"
    diff_mode: str = "text"
    enabled: bool = True
    last_checked_at: Optional[float] = None
    next_check_at: Optional[float] = None
    last_hash: str = ""
    last_snapshot: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "owner_key_id": self.owner_key_id,
            "kind": self.kind.value,
            "target": self.target,
            "platform": self.platform,
            "interval_seconds": self.interval_seconds,
            "condition": self.condition,
            "alert": self.alert,
            "diff_mode": self.diff_mode,
            "enabled": self.enabled,
            "last_checked_at": self.last_checked_at,
            "next_check_at": self.next_check_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class WatchCheck:
    id: str
    rule_id: str
    checked_at: float
    status: CheckStatus
    changed: bool = False
    condition_matched: bool = False
    alerted: bool = False
    summary: str = ""
    diff: str = ""
    added_words: int = 0
    removed_words: int = 0
    http_status: Optional[int] = None
    error: Optional[str] = None
    snapshot_hash: str = ""
    semantic_similarity: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "rule_id": self.rule_id,
            "checked_at": self.checked_at,
            "status": self.status.value,
            "changed": self.changed,
            "condition_matched": self.condition_matched,
            "alerted": self.alerted,
            "summary": self.summary,
            "diff": self.diff,
            "added_words": self.added_words,
            "removed_words": self.removed_words,
            "http_status": self.http_status,
            "error": self.error,
            "snapshot_hash": self.snapshot_hash,
            "semantic_similarity": self.semantic_similarity,
        }


@dataclass(frozen=True)
class WatchEvent:
    rule_id: str
    owner_key_id: Optional[str]
    type: str
    ts: float
    payload: Dict[str, Any] = field(default_factory=dict)
    id: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        cursor = f"{self.ts:.6f}"
        data = {
            "eventId": f"watch:{self.id}" if self.id is not None else None,
            "taskId": None,
            "ruleId": self.rule_id,
            "type": self.type,
            "ts": self.ts,
            "cursor": cursor,
            "attempt": None,
            "metadata": dict(self.payload),
        }
        return data


__all__ = [
    "CheckStatus",
    "WatchCheck",
    "WatchEvent",
    "WatchEventType",
    "WatchKind",
    "WatchRule",
    "new_check_id",
    "new_rule_id",
]
