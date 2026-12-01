"""SQLite vector index with an optional ``sqlite-vec`` accelerator.

Two backends, one interface:

* **sqlite-vec** — a real ``vec0`` virtual table, used when the extension is
  installed. Nearest-neighbour search happens inside SQLite.
* **python** — a bounded scan over the ``memories.embedding`` column with
  cosine similarity. This is the fallback on a bare install and the reason
  vector search never becomes a hard dependency.

Both backends are per-owner. The index stores only ``memory_id`` and the
vector; ownership and lifecycle stay authoritative in ``memories`` and are
re-checked on every read.
"""

from __future__ import annotations

import importlib.util
import json
import math
from typing import Any, List, Optional, Sequence, Tuple

from jiro.log import get_logger
from jiro.memory.embeddings import cosine

log = get_logger("jiro.memory.store")


class MemoryVectorIndex:
    """A SQLite-backed nearest-neighbour index."""

    def __init__(self, db: Any, *, dimensions: int = 384) -> None:
        self._db = db
        self._dimensions = dimensions
        self._backend: Optional[str] = None
        self._conn: Any = None
        self._sqlite_vec: Any = None

    @property
    def dimensions(self) -> int:
        return self._dimensions

    @property
    def backend(self) -> str:
        return self._backend or "uninitialized"

    def describe(self) -> dict:
        return {
            "backend": self.backend,
            "dimensions": self._dimensions,
            "accelerated": self._backend == "sqlite-vec",
        }

    async def ensure(self) -> bool:
        """Create the index if the accelerator is available.

        Returns whether ``sqlite-vec`` is in use. Never raises: an unavailable
        or broken extension degrades to the Python scan.
        """
        if self._backend is not None:
            return self._backend == "sqlite-vec"
        if getattr(self._db, "path", ":memory:") == ":memory:":
            self._backend = "python"
            return False
        if importlib.util.find_spec("sqlite_vec") is None:
            self._backend = "python"
            return False
        try:
            import aiosqlite
            import sqlite_vec  # type: ignore

            conn = await aiosqlite.connect(self._db.path)
            conn.row_factory = aiosqlite.Row
            await conn.enable_load_extension(True)
            await conn.load_extension(sqlite_vec.loadable_path())
            await conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS memory_vec USING vec0("
                "memory_id TEXT PRIMARY KEY, "
                f"embedding FLOAT[{self._dimensions}] distance_metric=cosine)"
            )
            await conn.commit()
            self._conn = conn
            self._sqlite_vec = sqlite_vec
            self._backend = "sqlite-vec"
            log.info("sqlite-vec vector index ready",
                     extra={"dimensions": self._dimensions})
            return True
        except Exception as exc:  # pragma: no cover - depends on native lib
            log.warning("sqlite-vec unavailable; using python cosine scan",
                        extra={"error": str(exc)[:200]})
            self._backend = "python"
            return False

    async def upsert(
        self, memory_id: str, vector: Sequence[float], *,
        owner_key_id: Optional[str] = None,
    ) -> None:
        await self.ensure()
        if self._backend != "sqlite-vec":
            return
        try:
            blob = self._sqlite_vec.serialize_float32(list(vector))
            await self._conn.execute(
                "INSERT OR REPLACE INTO memory_vec(memory_id, embedding)"
                " VALUES (?, ?)",
                (memory_id, blob),
            )
            await self._conn.commit()
        except Exception as exc:  # pragma: no cover - native failure
            log.warning("vector upsert failed", extra={"error": str(exc)[:200]})

    async def remove(self, memory_id: str) -> None:
        if self._backend != "sqlite-vec" or self._conn is None:
            return
        try:
            await self._conn.execute(
                "DELETE FROM memory_vec WHERE memory_id = ?", (memory_id,))
            await self._conn.commit()
        except Exception:  # pragma: no cover - native failure
            log.debug("vector delete failed", extra={"memory_id": memory_id})

    async def forget_owner(self, *, owner_key_id: Optional[str] = None) -> int:
        """Remove every indexed vector for an owner.

        Must run *before* the memory rows are purged: ownership lives in
        ``memories``, not in the vector table, so afterwards the ids are
        unrecoverable and the vectors would be orphaned.
        """
        return await self._forget_where("owner_key_id IS ?", (owner_key_id,))

    async def forget_scope(
        self, *, owner_key_id: Optional[str], scope: Any
    ) -> int:
        """Remove every indexed vector in one scope. Call before purging."""
        return await self._forget_where(
            "owner_key_id IS ? AND scope_kind = ? AND scope_id = ?",
            (owner_key_id, scope.kind.value, scope.scope_id),
        )

    async def _forget_where(self, clause: str, params: Tuple[Any, ...]) -> int:
        await self.ensure()
        if self._backend != "sqlite-vec" or self._conn is None:
            return 0
        rows = await self._db.fetchall(
            f"SELECT id FROM memories WHERE {clause}", params)
        ids = [str(row["id"]) for row in rows]
        if not ids:
            return 0
        try:
            for memory_id in ids:
                await self._conn.execute(
                    "DELETE FROM memory_vec WHERE memory_id = ?", (memory_id,))
            await self._conn.commit()
        except Exception as exc:  # pragma: no cover - native failure
            log.warning("vector purge failed", extra={
                "error": str(exc)[:200], "count": len(ids)})
            return 0
        return len(ids)

    async def search(
        self, vector: Sequence[float], *, limit: int = 10,
        owner_key_id: Optional[str] = None,
    ) -> List[Tuple[str, float]]:
        """Return ``(memory_id, similarity)``, best first."""
        await self.ensure()
        limit = max(1, min(int(limit), 500))
        if self._backend == "sqlite-vec":
            return await self._search_vec(vector, limit=limit)
        return await self._search_python(
            vector, limit=limit, owner_key_id=owner_key_id)

    async def count(self) -> int:
        await self.ensure()
        if self._backend == "sqlite-vec":
            row = await self._fetchone(
                "SELECT COUNT(*) AS n FROM memory_vec")
            return int(row["n"]) if row else 0
        row = await self._db.fetchone(
            "SELECT COUNT(*) AS n FROM memories WHERE embedding IS NOT NULL")
        return int(row["n"]) if row else 0

    async def close(self) -> None:
        if self._conn is not None:
            try:
                await self._conn.close()
            except Exception:  # pragma: no cover - shutdown best effort
                pass
            self._conn = None

    # ------------------------------------------------------------------ backends
    async def _search_vec(
        self, vector: Sequence[float], *, limit: int
    ) -> List[Tuple[str, float]]:
        try:
            blob = self._sqlite_vec.serialize_float32(list(vector))
            cursor = await self._conn.execute(
                "SELECT memory_id, distance FROM memory_vec"
                " WHERE embedding MATCH ? ORDER BY distance LIMIT ?",
                (blob, limit),
            )
            rows = await cursor.fetchall()
            await cursor.close()
        except Exception as exc:  # pragma: no cover - native failure
            log.warning("sqlite-vec search failed; using python scan",
                        extra={"error": str(exc)[:200]})
            return await self._search_python(vector, limit=limit)
        results: List[Tuple[str, float]] = []
        for row in rows:
            # Cosine distance is in [0, 2]; map it to a similarity in [0, 1].
            distance = float(row[1])
            results.append((str(row[0]), max(0.0, min(1.0, 1.0 - distance / 2.0))))
        return results

    async def _search_python(
        self, vector: Sequence[float], *, limit: int,
        owner_key_id: Optional[str] = None,
    ) -> List[Tuple[str, float]]:
        rows = await self._db.fetchall(
            "SELECT id, embedding FROM memories"
            " WHERE owner_key_id IS ? AND status = 'active'"
            "   AND embedding IS NOT NULL LIMIT 2000",
            (owner_key_id,),
        )
        scored: List[Tuple[str, float]] = []
        for row in rows:
            try:
                stored = json.loads(row["embedding"])
            except (TypeError, ValueError):
                continue
            similarity = cosine(vector, stored)
            if math.isfinite(similarity):
                scored.append((str(row["id"]), similarity))
        scored.sort(key=lambda item: -item[1])
        return scored[:limit]

    async def _fetchone(self, sql: str) -> Optional[Any]:
        cursor = await self._conn.execute(sql)
        row = await cursor.fetchone()
        await cursor.close()
        return row


__all__ = ["MemoryVectorIndex"]
