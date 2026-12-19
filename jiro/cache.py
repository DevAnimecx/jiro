"""Cache manager: SQLite by default, in-memory LRU optional.

Keys are sha256 digests of the normalized request, so cached responses can be
served in well under 50 ms (PRD A6.7). There is no Redis and no Postgres: the
SQLite backend writes into the same single-file database as everything else.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import OrderedDict
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from jiro.db import Database

from jiro.log import get_logger

log = get_logger("jiro.cache")


def search_filter_key(req: Any) -> str:
    """Filters are part of the search cache identity, not post-processing."""
    return "|".join([
        ",".join(getattr(req, "include_domains", None) or []),
        ",".join(getattr(req, "exclude_domains", None) or []),
        getattr(req, "start_date", None) or "",
        getattr(req, "end_date", None) or "",
        getattr(req, "category", None) or "",
        getattr(req, "time_range", None) or "any",
    ])


def search_cache_key(cache: Any, req: Any) -> str:
    """Cache key for a search request, mirroring SearchOrchestrator."""
    return cache.make_key(
        "search", req.engine, req.q, req.type, req.num, req.start,
        req.location, req.language, req.safe, req.time_range, req.device,
        req.gl, req.hl, req.mode, getattr(req, "depth", "basic"),
        search_filter_key(req),
    )


class MemoryCache:
    def __init__(self, max_entries: int = 4096) -> None:
        self._store: "OrderedDict[str, tuple[Any, float]]" = OrderedDict()
        self.max_entries = max_entries

    def get(self, key: str, ttl: int) -> Optional[Any]:
        item = self._store.get(key)
        if item is None:
            return None
        payload, expires = item
        if time.time() > expires:
            self._store.pop(key, None)
            return None
        self._store.move_to_end(key)
        return payload

    def put(self, key: str, payload: Any, ttl: int) -> None:
        self._store[key] = (payload, time.time() + ttl)
        self._store.move_to_end(key)
        while len(self._store) > self.max_entries:
            self._store.popitem(last=False)


class CacheManager:
    """SQLite or in-memory cache. One file, no external service."""

    def __init__(self, db: Optional["Database"] = None, *, memory: bool = False,
                 ttl: int = 3600) -> None:
        self.db = db
        self.memory = memory
        self.ttl = ttl
        self._mem: Optional[MemoryCache] = MemoryCache() if memory else None
        self._backend = "memory" if memory else "sqlite"

    @staticmethod
    def make_key(*parts: Any) -> str:
        raw = "|".join(str(p) for p in parts)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    async def get(self, key: str, ttl: Optional[int] = None) -> Optional[Any]:
        ttl = ttl if ttl is not None else self.ttl
        if self._mem is not None:
            hit = self._mem.get(key, ttl)
            if hit is not None:
                return hit
        if self.db is not None:
            row = await self.db.cache_get(key)
            if row is not None:
                return row["payload"]
        return None

    async def put(self, key: str, payload: Any, *, engine: str = "",
                  kind: str = "search", ttl: Optional[int] = None) -> None:
        ttl = ttl if ttl is not None else self.ttl
        if self._mem is not None:
            self._mem.put(key, payload, ttl)
        if self.db is not None:
            await self.db.cache_put(key, payload, engine=engine, kind=kind, ttl=ttl)

    async def stats(self) -> dict:
        stats: dict = {"backend": self._backend, "ttl": self.ttl}
        if self.db is not None:
            stats.update(await self.db.cache_stats())
        return stats

    async def clear(self) -> int:
        if self._mem is not None:
            self._mem._store.clear()  # noqa: SLF001
        if self.db is not None:
            return await self.db.cache_clear()
        return 0

    def to_json(self) -> str:
        return json.dumps({"ttl": self.ttl})
