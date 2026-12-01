"""Temporal index: what a URL looked like, and when.

Every scrape can record a snapshot. Snapshots are content-hashed, so
re-scraping an unchanged page adds nothing, and a changed page adds exactly one
row. That makes three questions answerable without a document store:

* **timeline** — every distinct version of a URL, newest first.
* **diff** — what changed between a date and now.
* **staleness** — how old the newest observation is.

URLs are normalised (scheme, host, default port, fragment) so cosmetic
differences do not create parallel histories. Snapshots are per-owner; the URL
alone is never a security boundary.
"""

from __future__ import annotations

import calendar
import difflib
import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

from jiro.memory.errors import MemoryValidationError
from jiro.memory.types import to_iso

_WINDOW = re.compile(r"^(?P<value>\d+)(?P<unit>[smhdw])$")
_DEFAULT_PORTS = {"http": 80, "https": 443}


def normalise_url(url: str) -> str:
    """Canonical form for snapshot grouping."""
    raw = (url or "").strip()
    if not raw:
        raise MemoryValidationError("url must be a non-empty string")
    if "://" not in raw:
        raw = "https://" + raw
    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise MemoryValidationError(
            f"unsupported url scheme '{scheme}'",
            details={"allowed": ["http", "https"]},
        )
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise MemoryValidationError(f"'{url}' has no host")
    port = parts.port
    netloc = host if port in (None, _DEFAULT_PORTS.get(scheme)) else f"{host}:{port}"
    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, parts.query, ""))


def parse_since(value: Any, *, now: Optional[float] = None) -> float:
    """Parse an epoch, ISO date, or relative window such as ``30d``."""
    moment = time.time() if now is None else float(now)
    if value is None or value == "":
        return moment - 7 * 86400
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().lower()
    match = _WINDOW.match(text)
    if match:
        amount = int(match.group("value"))
        unit = match.group("unit")
        seconds = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]
        return moment - amount * seconds
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            parsed = time.strptime(text, fmt)
            return float(calendar.timegm(parsed))
        except ValueError:
            continue
    raise MemoryValidationError(
        f"could not parse '{value}' as a date or window",
        details={"examples": ["2026-11-01", "2026-11-01T12:00:00Z", "30d"]},
    )


@dataclass(frozen=True)
class Snapshot:
    id: int
    url: str
    fetched_at: float
    content_hash: str
    title: str = ""
    content_text: str = ""
    status_code: Optional[int] = None
    etag: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self, *, include_content: bool = False) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "id": self.id,
            "url": self.url,
            "fetched_at": to_iso(self.fetched_at),
            "content_hash": self.content_hash,
            "title": self.title,
            "status_code": self.status_code,
            "etag": self.etag,
            "metadata": self.metadata,
            "content_chars": len(self.content_text),
        }
        if include_content:
            payload["content"] = self.content_text
        return payload


@dataclass(frozen=True)
class SnapshotDiff:
    url: str
    since: float
    changed: bool
    from_snapshot: Optional[Snapshot] = None
    to_snapshot: Optional[Snapshot] = None
    added_lines: List[str] = field(default_factory=list)
    removed_lines: List[str] = field(default_factory=list)
    similarity: Optional[float] = None
    staleness_seconds: Optional[float] = None
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "url": self.url,
            "since": to_iso(self.since),
            "changed": self.changed,
            "reason": self.reason,
            "from": self.from_snapshot.to_dict() if self.from_snapshot else None,
            "to": self.to_snapshot.to_dict() if self.to_snapshot else None,
            "added_lines": self.added_lines[:50],
            "removed_lines": self.removed_lines[:50],
            "added_count": len(self.added_lines),
            "removed_count": len(self.removed_lines),
            "similarity": (round(self.similarity, 4)
                           if self.similarity is not None else None),
            "staleness_seconds": self.staleness_seconds,
        }


class TemporalIndex:
    """Durable URL snapshot history."""

    def __init__(
        self, db: Any, *, max_content_chars: int = 200_000,
        clock=time.time,
    ) -> None:
        self._db = db
        self._max_content_chars = max(1000, int(max_content_chars))
        self._clock = clock

    async def record(
        self, url: str, content: str, *, owner_key_id: Optional[str] = None,
        title: str = "", status_code: Optional[int] = None,
        etag: Optional[str] = None, metadata: Optional[Dict[str, Any]] = None,
        fetched_at: Optional[float] = None,
    ) -> Tuple[Snapshot, bool]:
        """Record a version. Returns ``(snapshot, created)``.

        Content is compared with the *latest* observation only. Re-scraping an
        unchanged page adds nothing; a page that changes and later reverts adds
        a new row, so the timeline shows the revert instead of hiding it.
        """
        normalised = normalise_url(url)
        body = self._clean(content)
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        owner = owner_key_id or ""
        observed = self._clock() if fetched_at is None else float(fetched_at)

        latest = await self.latest(normalised, owner_key_id=owner_key_id)
        if latest is not None and latest.content_hash == digest:
            return latest, False

        await self._db.execute(
            "INSERT INTO memory_url_snapshots("
            " owner_key_id, url, fetched_at, content_hash, title,"
            " content_text, status_code, etag, metadata)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                owner, normalised, observed, digest, title[:500], body,
                status_code, etag, json.dumps(metadata or {}, default=str)[:8000],
            ),
        )
        row = await self._db.fetchone(
            "SELECT * FROM memory_url_snapshots"
            " WHERE owner_key_id = ? AND url = ? AND content_hash = ?"
            " ORDER BY id DESC LIMIT 1",
            (owner, normalised, digest),
        )
        assert row is not None
        return self._row_to_snapshot(row), True

    async def timeline(
        self, url: str, *, owner_key_id: Optional[str] = None,
        since: Optional[float] = None, limit: int = 50,
    ) -> List[Snapshot]:
        normalised = normalise_url(url)
        sql = (
            "SELECT * FROM memory_url_snapshots"
            " WHERE owner_key_id = ? AND url = ?"
        )
        params: List[Any] = [owner_key_id or "", normalised]
        if since is not None:
            sql += " AND fetched_at >= ?"
            params.append(float(since))
        sql += " ORDER BY fetched_at DESC, id DESC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        rows = await self._db.fetchall(sql, tuple(params))
        return [self._row_to_snapshot(row) for row in rows]

    async def latest(
        self, url: str, *, owner_key_id: Optional[str] = None
    ) -> Optional[Snapshot]:
        normalised = normalise_url(url)
        row = await self._db.fetchone(
            "SELECT * FROM memory_url_snapshots"
            " WHERE owner_key_id = ? AND url = ?"
            " ORDER BY fetched_at DESC, id DESC LIMIT 1",
            (owner_key_id or "", normalised),
        )
        return self._row_to_snapshot(row) if row else None

    async def latest_at_or_before(
        self, url: str, moment: float, *,
        owner_key_id: Optional[str] = None,
    ) -> Optional[Snapshot]:
        normalised = normalise_url(url)
        row = await self._db.fetchone(
            "SELECT * FROM memory_url_snapshots"
            " WHERE owner_key_id = ? AND url = ? AND fetched_at <= ?"
            " ORDER BY fetched_at DESC, id DESC LIMIT 1",
            (owner_key_id or "", normalised, float(moment)),
        )
        return self._row_to_snapshot(row) if row else None

    async def diff(
        self, url: str, *, since: Any = None,
        owner_key_id: Optional[str] = None,
    ) -> SnapshotDiff:
        now = self._clock()
        moment = parse_since(since, now=now)
        normalised = normalise_url(url)
        before = await self.latest_at_or_before(
            normalised, moment, owner_key_id=owner_key_id)
        after = await self.latest(normalised, owner_key_id=owner_key_id)
        if after is None:
            return SnapshotDiff(
                url=normalised, since=moment, changed=False,
                reason="no snapshots recorded for this url")
        staleness = max(0.0, now - after.fetched_at)
        if before is None:
            return SnapshotDiff(
                url=normalised, since=moment, changed=False,
                to_snapshot=after, staleness_seconds=staleness,
                reason="no snapshot at or before the requested date")
        if before.id == after.id:
            return SnapshotDiff(
                url=normalised, since=moment, changed=False,
                from_snapshot=before, to_snapshot=after,
                similarity=1.0, staleness_seconds=staleness,
                reason="content unchanged since the requested date")

        before_lines = before.content_text.splitlines()
        after_lines = after.content_text.splitlines()
        matcher = difflib.SequenceMatcher(None, before_lines, after_lines)
        added: List[str] = []
        removed: List[str] = []
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag in ("replace", "insert"):
                added.extend(line for line in after_lines[j1:j2] if line.strip())
            if tag in ("replace", "delete"):
                removed.extend(line for line in before_lines[i1:i2] if line.strip())
        return SnapshotDiff(
            url=normalised,
            since=moment,
            changed=before.content_hash != after.content_hash,
            from_snapshot=before,
            to_snapshot=after,
            added_lines=added,
            removed_lines=removed,
            similarity=matcher.ratio(),
            staleness_seconds=staleness,
            reason="content changed" if before.content_hash != after.content_hash
            else "content identical",
        )

    async def staleness(
        self, url: str, *, owner_key_id: Optional[str] = None
    ) -> Optional[float]:
        latest = await self.latest(url, owner_key_id=owner_key_id)
        if latest is None:
            return None
        return max(0.0, self._clock() - latest.fetched_at)

    async def count(
        self, *, owner_key_id: Optional[str] = None,
        url: Optional[str] = None,
    ) -> int:
        sql = "SELECT COUNT(*) AS n FROM memory_url_snapshots WHERE owner_key_id = ?"
        params: List[Any] = [owner_key_id or ""]
        if url:
            sql += " AND url = ?"
            params.append(normalise_url(url))
        row = await self._db.fetchone(sql, tuple(params))
        return int(row["n"]) if row else 0

    async def urls(
        self, *, owner_key_id: Optional[str] = None, limit: int = 50
    ) -> List[Dict[str, Any]]:
        rows = await self._db.fetchall(
            "SELECT url, COUNT(*) AS versions, MAX(fetched_at) AS last_seen"
            " FROM memory_url_snapshots WHERE owner_key_id = ?"
            " GROUP BY url ORDER BY last_seen DESC LIMIT ?",
            (owner_key_id or "", max(1, min(int(limit), 500))),
        )
        return [
            {
                "url": row["url"],
                "versions": int(row["versions"]),
                "last_seen": to_iso(float(row["last_seen"])),
            }
            for row in rows
        ]

    async def forget(
        self, *, owner_key_id: Optional[str] = None,
        url: Optional[str] = None,
    ) -> int:
        sql = "SELECT COUNT(*) AS n FROM memory_url_snapshots WHERE owner_key_id = ?"
        params: List[Any] = [owner_key_id or ""]
        if url:
            sql += " AND url = ?"
            params.append(normalise_url(url))
        row = await self._db.fetchone(sql, tuple(params))
        removed = int(row["n"]) if row else 0
        delete = "DELETE FROM memory_url_snapshots WHERE owner_key_id = ?"
        delete_params: List[Any] = [owner_key_id or ""]
        if url:
            delete += " AND url = ?"
            delete_params.append(normalise_url(url))
        await self._db.execute(delete, tuple(delete_params))
        return removed

    async def purge_retention(self, *, retention_days: int, limit: int = 500) -> int:
        if retention_days <= 0:
            return 0
        cutoff = self._clock() - retention_days * 86400
        bound = max(1, min(int(limit), 5000))
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                "DELETE FROM memory_url_snapshots WHERE id IN ("
                " SELECT id FROM memory_url_snapshots"
                " WHERE fetched_at < ? LIMIT ?)",
                (cutoff, bound),
            )
            removed = int(cursor.rowcount) if cursor.rowcount > 0 else 0
            await cursor.close()
        return removed

    # ------------------------------------------------------------------ helpers
    def _clean(self, content: str) -> str:
        text = content or ""
        if len(text) > self._max_content_chars:
            text = text[: self._max_content_chars]
        # Normalise line endings and trailing whitespace so a CRLF-only change
        # is not reported as a content change.
        return "\n".join(line.rstrip() for line in text.splitlines())

    def _row_to_snapshot(self, row: Any) -> Snapshot:
        try:
            metadata = json.loads(row["metadata"] or "{}")
        except (TypeError, ValueError):
            metadata = {}
        return Snapshot(
            id=int(row["id"]),
            url=str(row["url"]),
            fetched_at=float(row["fetched_at"]),
            content_hash=str(row["content_hash"]),
            title=str(row["title"]),
            content_text=str(row["content_text"]),
            status_code=(int(row["status_code"])
                         if row["status_code"] is not None else None),
            etag=row["etag"],
            metadata=metadata if isinstance(metadata, dict) else {},
        )


__all__ = [
    "Snapshot",
    "SnapshotDiff",
    "TemporalIndex",
    "normalise_url",
    "parse_since",
]
