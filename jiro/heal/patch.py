"""Durable storage for schemas, repair patches and validation samples."""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from jiro.db import Database
from jiro.heal.types import (
    HealPatch,
    HealSample,
    HealStatus,
    ScraperSchema,
)

REQUIRED_TABLES = ("heal_schemas", "heal_patches", "heal_samples")

_PATCH_COLUMNS = (
    "id, scraper, status, before_schema, after_schema, diff, pass_rate,"
    " sample_count, source, error, review_required, created_at"
)


def _loads(raw: Optional[str]) -> Any:
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return {}


def _patch(row: Dict[str, Any]) -> HealPatch:
    return HealPatch(
        id=row["id"],
        scraper=row["scraper"],
        status=HealStatus(row["status"]),
        before=ScraperSchema.from_dict(_loads(row["before_schema"])),
        after=ScraperSchema.from_dict(_loads(row["after_schema"])),
        diff=row["diff"] or "",
        pass_rate=float(row["pass_rate"] or 0.0),
        sample_count=int(row["sample_count"] or 0),
        source=row["source"] or "heuristic",
        error=row["error"],
        review_required=bool(row["review_required"]),
        created_at=float(row["created_at"]),
    )


class HealStore:
    """SQLite persistence for the heal subsystem."""

    def __init__(self, db: Database, *, clock: Any = time.time) -> None:
        self._db = db
        self._clock = clock

    async def verify_schema(self) -> None:
        await self._db.verify_schema(REQUIRED_TABLES)

    # --------------------------------------------------------------- schemas

    async def current(self, scraper: str) -> Optional[ScraperSchema]:
        row = await self._db.fetchone(
            "SELECT schema FROM heal_schemas WHERE scraper = ?", (scraper,))
        if row is None:
            return None
        try:
            return ScraperSchema.from_dict(_loads(row["schema"]))
        except (TypeError, ValueError):
            return None

    async def all_schemas(self) -> List[ScraperSchema]:
        rows = await self._db.fetchall(
            "SELECT schema FROM heal_schemas ORDER BY scraper ASC")
        schemas: List[ScraperSchema] = []
        for row in rows:
            try:
                schemas.append(ScraperSchema.from_dict(_loads(row["schema"])))
            except (TypeError, ValueError):
                continue
        return schemas

    async def save_schema(
        self, schema: ScraperSchema, *, needs_review: bool = False,
    ) -> None:
        now = self._clock()
        await self._db.execute(
            "INSERT INTO heal_schemas"
            " (scraper, version, schema, needs_review, updated_at)"
            " VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(scraper) DO UPDATE SET"
            " version = excluded.version,"
            " schema = excluded.schema,"
            " needs_review = excluded.needs_review,"
            " updated_at = excluded.updated_at"
            " WHERE excluded.version >= heal_schemas.version",
            (schema.name, schema.version, schema.to_json(),
             int(needs_review), now),
        )

    # ---------------------------------------------------------------- patches

    async def record_patch(self, patch: HealPatch) -> HealPatch:
        await self._db.execute(
            "INSERT INTO heal_patches ("
            "id, scraper, status, before_schema, after_schema, diff, pass_rate,"
            " sample_count, source, error, review_required, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                patch.id, patch.scraper, patch.status.value,
                patch.before.to_json(), patch.after.to_json(), patch.diff,
                patch.pass_rate, patch.sample_count, patch.source,
                patch.error, int(patch.review_required), patch.created_at,
            ),
        )
        return patch

    async def history(
        self, scraper: Optional[str] = None, *, limit: int = 50,
    ) -> List[HealPatch]:
        sql = f"SELECT {_PATCH_COLUMNS} FROM heal_patches"
        params: List[Any] = []
        if scraper:
            sql += " WHERE scraper = ?"
            params.append(scraper)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        rows = await self._db.fetchall(sql, tuple(params))
        return [_patch(row) for row in rows]

    # ---------------------------------------------------------------- samples

    async def add_sample(
        self, scraper: str, html: str, *, url: str = "",
        max_samples: int = 20,
    ) -> None:
        await self._db.execute(
            "INSERT INTO heal_samples (scraper, url, html, captured_at)"
            " VALUES (?, ?, ?, ?)",
            (scraper, url, html, self._clock()),
        )
        await self._db.execute(
            "DELETE FROM heal_samples WHERE scraper = ? AND id NOT IN ("
            " SELECT id FROM heal_samples WHERE scraper = ?"
            " ORDER BY captured_at DESC, id DESC LIMIT ?)",
            (scraper, scraper, max(1, int(max_samples))),
        )

    async def samples(
        self, scraper: str, *, limit: int = 3,
    ) -> List[HealSample]:
        rows = await self._db.fetchall(
            "SELECT html, url, captured_at FROM heal_samples"
            " WHERE scraper = ? ORDER BY captured_at DESC, id DESC LIMIT ?",
            (scraper, max(1, min(int(limit), 50))),
        )
        return [
            HealSample(
                html=row["html"], url=row["url"] or "",
                captured_at=float(row["captured_at"]),
            )
            for row in rows
        ]


__all__ = ["HealStore", "REQUIRED_TABLES"]
