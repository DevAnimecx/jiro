"""SQLite storage for watch rules, check history and the event stream."""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from jiro.db import Database
from jiro.watch.types import (
    CheckStatus,
    WatchCheck,
    WatchEvent,
    WatchKind,
    WatchRule,
)

REQUIRED_TABLES = ("watch_rules", "watch_checks", "watch_events")

_RULE_COLUMNS = (
    "id, owner_key_id, kind, target, platform, interval_seconds, condition,"
    " alert, diff_mode, enabled, last_checked_at, next_check_at, last_hash,"
    " last_snapshot, metadata, created_at, updated_at"
)
_CHECK_COLUMNS = (
    "id, rule_id, checked_at, status, changed, condition_matched, alerted,"
    " summary, diff, added_words, removed_words, http_status, error,"
    " snapshot_hash, semantic_similarity"
)
_UPDATABLE = {
    "kind", "target", "platform", "interval_seconds", "condition", "alert",
    "diff_mode", "enabled", "last_checked_at", "next_check_at", "last_hash",
    "last_snapshot", "metadata",
}


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _loads(raw: Optional[str], default: Any = None) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _rule(row: Dict[str, Any]) -> WatchRule:
    return WatchRule(
        id=row["id"],
        owner_key_id=row["owner_key_id"],
        kind=WatchKind(row["kind"]),
        target=row["target"],
        platform=row["platform"] or "",
        interval_seconds=float(row["interval_seconds"]),
        condition=row["condition"] or "changed",
        alert=row["alert"] or "mcp",
        diff_mode=row["diff_mode"] or "text",
        enabled=bool(row["enabled"]),
        last_checked_at=row["last_checked_at"],
        next_check_at=row["next_check_at"],
        last_hash=row["last_hash"] or "",
        last_snapshot=row["last_snapshot"] or "",
        metadata=_loads(row["metadata"], {}) or {},
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
    )


def _check(row: Dict[str, Any]) -> WatchCheck:
    return WatchCheck(
        id=row["id"],
        rule_id=row["rule_id"],
        checked_at=float(row["checked_at"]),
        status=CheckStatus(row["status"]),
        changed=bool(row["changed"]),
        condition_matched=bool(row["condition_matched"]),
        alerted=bool(row["alerted"]),
        summary=row["summary"] or "",
        diff=row["diff"] or "",
        added_words=int(row["added_words"] or 0),
        removed_words=int(row["removed_words"] or 0),
        http_status=row["http_status"],
        error=row["error"],
        snapshot_hash=row["snapshot_hash"] or "",
        semantic_similarity=row["semantic_similarity"],
    )


def _event(row: Dict[str, Any]) -> WatchEvent:
    return WatchEvent(
        id=row["id"],
        rule_id=row["rule_id"],
        owner_key_id=row["owner_key_id"],
        type=row["type"],
        ts=float(row["ts"]),
        payload=_loads(row["payload"], {}) or {},
    )


class WatchRepository:
    """Owner-scoped CRUD plus the scheduler's atomic claim."""

    def __init__(self, db: Database, *, clock: Any = time.time) -> None:
        self._db = db
        self._clock = clock

    async def verify_schema(self) -> None:
        await self._db.verify_schema(REQUIRED_TABLES)

    # ----------------------------------------------------------------- rules

    async def create(self, rule: WatchRule) -> WatchRule:
        await self._db.execute(
            "INSERT INTO watch_rules ("
            "id, owner_key_id, kind, target, platform, interval_seconds,"
            " condition, alert, diff_mode, enabled, last_checked_at,"
            " next_check_at, last_hash, last_snapshot, metadata, created_at,"
            " updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rule.id, rule.owner_key_id, rule.kind.value, rule.target,
                rule.platform, rule.interval_seconds, rule.condition,
                rule.alert, rule.diff_mode, int(rule.enabled),
                rule.last_checked_at, rule.next_check_at, rule.last_hash,
                rule.last_snapshot, _dumps(rule.metadata), rule.created_at,
                rule.updated_at,
            ),
        )
        stored = await self.get(rule.id, owner_key_id=rule.owner_key_id)
        if stored is None:  # pragma: no cover - insert always lands
            raise RuntimeError("watch rule vanished after insert")
        return stored

    async def get(
        self, rule_id: str, *, owner_key_id: Optional[str]
    ) -> Optional[WatchRule]:
        row = await self._db.fetchone(
            f"SELECT {_RULE_COLUMNS} FROM watch_rules"
            " WHERE id = ? AND owner_key_id IS ?",
            (rule_id, owner_key_id),
        )
        return _rule(row) if row else None

    async def list_rules(
        self, *, owner_key_id: Optional[str],
        enabled: Optional[bool] = None, limit: int = 50,
    ) -> List[WatchRule]:
        sql = f"SELECT {_RULE_COLUMNS} FROM watch_rules WHERE owner_key_id IS ?"
        params: List[Any] = [owner_key_id]
        if enabled is not None:
            sql += " AND enabled = ?"
            params.append(int(enabled))
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        rows = await self._db.fetchall(sql, tuple(params))
        return [_rule(row) for row in rows]

    async def count_rules(self, *, owner_key_id: Optional[str]) -> int:
        row = await self._db.fetchone(
            "SELECT COUNT(*) AS n FROM watch_rules WHERE owner_key_id IS ?",
            (owner_key_id,),
        )
        return int(row["n"]) if row else 0

    async def update(
        self, rule_id: str, *, owner_key_id: Optional[str], **fields: Any
    ) -> Optional[WatchRule]:
        updates = {key: value for key, value in fields.items()
                   if key in _UPDATABLE}
        if not updates:
            return await self.get(rule_id, owner_key_id=owner_key_id)
        if "enabled" in updates:
            updates["enabled"] = int(bool(updates["enabled"]))
        if "metadata" in updates:
            updates["metadata"] = _dumps(updates["metadata"])
        updates["updated_at"] = self._clock()
        assignments = ", ".join(f"{key} = ?" for key in updates)
        params = list(updates.values()) + [rule_id, owner_key_id]
        await self._db.execute(
            f"UPDATE watch_rules SET {assignments}"
            " WHERE id = ? AND owner_key_id IS ?",
            tuple(params),
        )
        return await self.get(rule_id, owner_key_id=owner_key_id)

    async def delete(
        self, rule_id: str, *, owner_key_id: Optional[str]
    ) -> bool:
        rule = await self.get(rule_id, owner_key_id=owner_key_id)
        if rule is None:
            return False
        async with self._db.transaction() as conn:
            await conn.execute(
                "DELETE FROM watch_checks WHERE rule_id = ?", (rule_id,))
            await conn.execute(
                "DELETE FROM watch_events WHERE rule_id = ?", (rule_id,))
            cursor = await conn.execute(
                "DELETE FROM watch_rules WHERE id = ? AND owner_key_id IS ?",
                (rule_id, owner_key_id),
            )
            return cursor.rowcount == 1

    # ------------------------------------------------------------- scheduler

    async def due(self, *, now: float, limit: int = 20) -> List[WatchRule]:
        rows = await self._db.fetchall(
            f"SELECT {_RULE_COLUMNS} FROM watch_rules"
            " WHERE enabled = 1 AND next_check_at IS NOT NULL"
            "   AND next_check_at <= ?"
            " ORDER BY next_check_at ASC LIMIT ?",
            (now, max(1, min(int(limit), 200))),
        )
        return [_rule(row) for row in rows]

    async def claim(
        self, rule_id: str, *, now: float, next_check_at: float
    ) -> bool:
        """Move a due rule forward atomically.

        ``next_check_at <= now`` is part of the WHERE clause, so two processes
        that race on the same row cannot both win.
        """
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                "UPDATE watch_rules SET next_check_at = ?, updated_at = ?"
                " WHERE id = ? AND enabled = 1"
                "   AND next_check_at IS NOT NULL AND next_check_at <= ?",
                (next_check_at, now, rule_id, now),
            )
            return cursor.rowcount == 1

    # --------------------------------------------------------------- history

    async def add_check(self, check: WatchCheck) -> WatchCheck:
        await self._db.execute(
            "INSERT INTO watch_checks ("
            "id, rule_id, checked_at, status, changed, condition_matched,"
            " alerted, summary, diff, added_words, removed_words, http_status,"
            " error, snapshot_hash, semantic_similarity"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                check.id, check.rule_id, check.checked_at, check.status.value,
                int(check.changed), int(check.condition_matched),
                int(check.alerted), check.summary, check.diff,
                check.added_words, check.removed_words, check.http_status,
                check.error, check.snapshot_hash, check.semantic_similarity,
            ),
        )
        row = await self._db.fetchone(
            f"SELECT {_CHECK_COLUMNS} FROM watch_checks WHERE id = ?",
            (check.id,),
        )
        if row is None:  # pragma: no cover
            raise RuntimeError("watch check vanished after insert")
        return _check(row)

    async def history(
        self, rule_id: str, *, owner_key_id: Optional[str],
        since: Optional[float] = None, limit: int = 200,
    ) -> List[WatchCheck]:
        rule = await self.get(rule_id, owner_key_id=owner_key_id)
        if rule is None:
            return []
        sql = f"SELECT {_CHECK_COLUMNS} FROM watch_checks WHERE rule_id = ?"
        params: List[Any] = [rule_id]
        if since is not None:
            sql += " AND checked_at >= ?"
            params.append(since)
        sql += " ORDER BY checked_at DESC LIMIT ?"
        params.append(max(1, min(int(limit), 1_000)))
        rows = await self._db.fetchall(sql, tuple(params))
        return [_check(row) for row in rows]

    async def prune(self, *, before: float) -> int:
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                "DELETE FROM watch_checks WHERE checked_at < ?", (before,))
            await conn.execute(
                "DELETE FROM watch_events WHERE ts < ?", (before,))
            return cursor.rowcount or 0

    # ---------------------------------------------------------------- events

    async def add_event(self, event: WatchEvent) -> WatchEvent:
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                "INSERT INTO watch_events"
                " (rule_id, owner_key_id, type, ts, payload)"
                " VALUES (?, ?, ?, ?, ?)"
                " RETURNING id, rule_id, owner_key_id, type, ts, payload",
                (event.rule_id, event.owner_key_id, event.type, event.ts,
                 _dumps(event.payload)),
            )
            row = await cursor.fetchone()
        if row is None:  # pragma: no cover
            raise RuntimeError("watch event vanished after insert")
        return _event(dict(row))

    async def events_since(
        self, *, owner_key_id: Optional[str], after: Optional[float] = None,
        limit: int = 50,
    ) -> List[WatchEvent]:
        sql = ("SELECT id, rule_id, owner_key_id, type, ts, payload"
               " FROM watch_events WHERE owner_key_id IS ?")
        params: List[Any] = [owner_key_id]
        if after is not None:
            sql += " AND ts > ?"
            params.append(after)
        sql += " ORDER BY ts ASC, id ASC LIMIT ?"
        params.append(max(1, min(int(limit), 200)))
        rows = await self._db.fetchall(sql, tuple(params))
        return [_event(row) for row in rows]


__all__ = ["REQUIRED_TABLES", "WatchRepository"]
