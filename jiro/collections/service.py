"""Private collections: operator-scoped ingestion and FTS5/BM25 search.

Paths are only readable when they resolve inside an operator-registered root
(``collections.roots`` in config or ``JIRO_COLLECTION_ROOTS``). API callers
cannot name arbitrary server paths. URL ingestion reuses the scraping client,
which enforces SSRF and robots.txt checks.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional, Tuple

from jiro.db import Database
from jiro.errors import JiroError

TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".html", ".htm", ".json", ".jsonl", ".csv", ".log"}
_MIME_BY_SUFFIX = {
    ".txt": "text/plain", ".md": "text/markdown", ".markdown": "text/markdown",
    ".html": "text/html", ".htm": "text/html", ".json": "application/json",
    ".jsonl": "application/x-ndjson", ".csv": "text/csv", ".log": "text/plain",
}
_TOKEN_RE = re.compile(r"[a-z0-9]+")


class CollectionError(JiroError):
    code = "collection_error"
    status_code = 400


class CollectionNotFound(CollectionError):
    code = "not_found"
    status_code = 404


class CollectionValidationError(CollectionError):
    code = "validation_error"
    status_code = 422


class CollectionAccessError(CollectionError):
    code = "collection_access_denied"
    status_code = 403


class _HTMLText(HTMLParser):
    _SKIP = {"script", "style", "noscript", "template", "svg", "head"}
    _BLOCK = {"p", "div", "br", "li", "ul", "ol", "tr", "td", "th", "h1", "h2",
              "h3", "h4", "h5", "h6", "section", "article", "header", "footer",
              "blockquote", "pre", "table"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self._skip_depth = 0
        self.title_parts: List[str] = []
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        tag = tag.lower()
        if tag == "title":
            self._in_title = True
            return
        if tag in self._SKIP:
            self._skip_depth += 1
        if tag in self._BLOCK and self._skip_depth == 0:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
            return
        if tag in self._SKIP and self._skip_depth:
            self._skip_depth -= 1
        if tag in self._BLOCK and self._skip_depth == 0:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._skip_depth == 0:
            self.parts.append(data)

    @property
    def title(self) -> str:
        return re.sub(r"\s+", " ", "".join(self.title_parts)).strip()

    @property
    def text(self) -> str:
        raw = "".join(self.parts).replace("\xa0", " ")
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw.splitlines()]
        return "\n".join(ln for ln in lines if ln).strip()


def html_to_text(html: str) -> Tuple[str, str]:
    parser = _HTMLText()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        stripped = re.sub(r"<[^>]+>", " ", html or "")
        return re.sub(r"\s+", " ", stripped).strip(), ""
    return parser.text, parser.title


def _flatten_json(value: Any, prefix: str, out: List[str]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            _flatten_json(item, f"{prefix}.{key}" if prefix else str(key), out)
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            _flatten_json(item, f"{prefix}[{idx}]", out)
    else:
        if value is None:
            return
        out.append(f"{prefix}: {value}" if prefix else str(value))


def json_to_text(raw: str) -> str:
    """Turn JSON or JSONL into readable lines for indexing."""
    text = (raw or "").strip()
    if not text:
        return ""
    lines: List[str] = []
    try:
        if text.startswith("["):
            data = json.loads(text)
            _flatten_json(data, "", lines)
        elif text.startswith("{"):
            try:
                data = json.loads(text)
                _flatten_json(data, "", lines)
            except json.JSONDecodeError:
                for line in text.splitlines():
                    if line.strip():
                        _flatten_json(json.loads(line), "", lines)
        else:
            for line in text.splitlines():
                if line.strip():
                    _flatten_json(json.loads(line), "", lines)
    except Exception:
        return text
    return "\n".join(lines).strip()


def chunk_text(content: str, *, size: int = 900,
               overlap: int = 150) -> List[Tuple[int, int, str]]:
    """Split text into overlapping chunks with exact offsets into ``content``."""
    text = content or ""
    n = len(text)
    if n == 0:
        return []
    size = max(120, int(size or 900))
    overlap = max(0, min(int(overlap or 0), size - 1))
    chunks: List[Tuple[int, int, str]] = []
    start = 0
    while start < n:
        end = min(n, start + size)
        if end < n:
            floor = start + max(1, size // 2)
            cut = text.rfind("\n\n", floor, end)
            if cut == -1:
                cut = text.rfind("\n", floor, end)
            if cut == -1:
                cut = text.rfind(" ", floor, end)
            if cut > start:
                end = cut
        s, e = start, end
        while s < e and text[s].isspace():
            s += 1
        while e > s and text[e - 1].isspace():
            e -= 1
        if e > s:
            chunks.append((s, e, text[s:e]))
        if end >= n:
            break
        next_start = max(end - overlap, s + 1)
        if next_start <= start:
            next_start = end
        start = next_start
    return chunks


class CollectionsService:
    """Create collections, ingest private documents, search them with BM25."""

    def __init__(self, db: Database, settings: Any = None, *,
                 scraper: Optional[Callable[[str], Awaitable[Dict[str, Any]]]] = None,
                 roots: Optional[Iterable[str]] = None) -> None:
        self.db = db
        self.settings = settings
        self.scraper = scraper
        cfg = getattr(settings, "collections", None) or {}
        self.chunk_chars = int(cfg.get("chunk_chars") or 900)
        self.chunk_overlap = int(cfg.get("chunk_overlap") or 150)
        self.max_file_bytes = int(cfg.get("max_file_bytes") or 2_000_000)
        self.max_search_results = int(cfg.get("max_search_results") or 20)
        self._extra_roots: List[Path] = []
        self._root_entries: List[Tuple[str, Path]] = []
        self._rebuild_roots(roots or [])

    # ------------------------------------------------------------- roots
    def _rebuild_roots(self, extra: Iterable[str] = ()) -> None:
        cfg = getattr(self.settings, "collections", None) or {}
        raw_roots = cfg.get("roots", [])
        if isinstance(raw_roots, str):
            raw_roots = [p for p in raw_roots.split(os.pathsep) if p]
        env_roots = [p for p in os.environ.get("JIRO_COLLECTION_ROOTS", "").split(os.pathsep) if p]
        candidates: List[str] = [str(p) for p in (raw_roots or [])]
        candidates.extend(env_roots)
        candidates.extend(str(p) for p in extra)
        candidates.extend(str(p) for p in self._extra_roots)
        entries: List[Tuple[str, Path]] = []
        used_names: Dict[str, int] = {}
        seen: set = set()
        for raw in candidates:
            try:
                path = Path(raw).expanduser().resolve()
            except Exception:
                continue
            if path in seen:
                continue
            seen.add(path)
            base = re.sub(r"[^a-zA-Z0-9_-]+", "-", path.name or "root").strip("-") or "root"
            base = base.lower()
            used_names[base] = used_names.get(base, 0) + 1
            alias = base if used_names[base] == 1 else f"{base}-{used_names[base]}"
            entries.append((alias, path))
        self._root_entries = entries

    def register_root(self, path: str) -> Dict[str, Any]:
        resolved = Path(path).expanduser().resolve()
        if resolved in self._extra_roots:
            return {"alias": self._alias_for(resolved), "path": str(resolved)}
        self._extra_roots.append(resolved)
        self._rebuild_roots()
        return {"alias": self._alias_for(resolved), "path": str(resolved)}

    def _alias_for(self, path: Path) -> str:
        for alias, root in self._root_entries:
            if root == path:
                return alias
        return path.name

    def roots(self) -> List[Dict[str, str]]:
        return [{"alias": alias, "path": str(path)} for alias, path in self._root_entries]

    def resolve_path(self, path_or_uri: str) -> Tuple[Path, str]:
        """Resolve a file path/URI, refusing anything outside registered roots."""
        raw = (path_or_uri or "").strip()
        if not raw:
            raise CollectionValidationError("path is required")
        if raw.startswith("root://"):
            rest = raw[len("root://"):]
            alias, _, rel = rest.partition("/")
            roots = dict(self._root_entries)
            if alias not in roots:
                raise CollectionAccessError(
                    f"unknown collection root alias: {alias}")
            root = roots[alias]
            candidate = root / rel
            try:
                resolved = candidate.resolve()
                resolved.relative_to(root)
            except Exception as exc:
                raise CollectionAccessError(
                    "path escapes the registered collection root") from exc
            if not resolved.exists() or not resolved.is_file():
                raise CollectionNotFound(f"file not found under root {alias}")
            return resolved, f"root://{alias}/{rel.lstrip('/')}"
        if any(ch in raw for ch in ("\x00",)):
            raise CollectionValidationError("invalid path")
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = Path.cwd() / candidate
        try:
            resolved = candidate.resolve()
        except Exception as exc:
            raise CollectionValidationError(f"invalid path: {exc}") from exc
        for alias, root in self._root_entries:
            try:
                rel = resolved.relative_to(root)
            except ValueError:
                continue
            if not resolved.exists() or not resolved.is_file():
                raise CollectionNotFound("file not found in registered collection root")
            return resolved, f"root://{alias}/{rel.as_posix()}"
        raise CollectionAccessError(
            "path is outside operator-registered collection roots; "
            "add the directory to collections.roots or JIRO_COLLECTION_ROOTS")

    # --------------------------------------------------------- collections
    async def create_collection(self, name: str, description: str = "",
                                owner_key_id: Optional[str] = None) -> Dict[str, Any]:
        clean = re.sub(r"\s+", " ", (name or "").strip())
        if not clean or len(clean) > 100:
            raise CollectionValidationError("collection name must be 1-100 characters")
        existing = await self.db.fetchone(
            "SELECT id FROM collections WHERE name = ? COLLATE NOCASE", (clean,))
        if existing:
            raise CollectionValidationError(f"collection already exists: {clean}")
        cid = f"col_{secrets.token_hex(6)}"
        now = time.time()
        await self.db.execute(
            "INSERT INTO collections (id, name, description, owner_key_id, metadata, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (cid, clean, (description or "").strip()[:500], owner_key_id, "{}", now, now),
        )
        return await self.get_collection(cid)

    async def get_collection(self, collection_id: str) -> Dict[str, Any]:
        row = await self.db.fetchone(
            "SELECT * FROM collections WHERE id = ?", (collection_id,))
        if not row:
            raise CollectionNotFound(f"collection not found: {collection_id}")
        stats = await self._stats(collection_id)
        return {
            "id": row["id"], "name": row["name"],
            "description": row["description"] or "",
            "owner_key_id": row["owner_key_id"],
            "created_at": row["created_at"], "updated_at": row["updated_at"],
            **stats,
        }

    async def _stats(self, collection_id: str) -> Dict[str, int]:
        docs = await self.db.fetchone(
            "SELECT COUNT(*) AS n FROM collection_documents WHERE collection_id = ?",
            (collection_id,))
        chunks = await self.db.fetchone(
            "SELECT COUNT(*) AS n FROM collection_chunks WHERE collection_id = ?",
            (collection_id,))
        return {"document_count": int(docs["n"]) if docs else 0,
                "chunk_count": int(chunks["n"]) if chunks else 0}

    async def list_collections(self, *, owner_key_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if owner_key_id is not None:
            rows = await self.db.fetchall(
                "SELECT * FROM collections WHERE owner_key_id = ? "
                "ORDER BY updated_at DESC", (owner_key_id,))
        else:
            rows = await self.db.fetchall(
                "SELECT * FROM collections ORDER BY updated_at DESC")
        out: List[Dict[str, Any]] = []
        for row in rows:
            stats = await self._stats(row["id"])
            out.append({
                "id": row["id"], "name": row["name"],
                "description": row["description"] or "",
                "owner_key_id": row["owner_key_id"],
                "created_at": row["created_at"], "updated_at": row["updated_at"],
                **stats,
            })
        return out

    async def delete_collection(self, collection_id: str) -> bool:
        await self.get_collection(collection_id)
        async with self.db.transaction() as conn:
            await conn.execute(
                "DELETE FROM collection_chunks_fts WHERE collection_id = ?",
                (collection_id,))
            await conn.execute(
                "DELETE FROM collection_chunks WHERE collection_id = ?",
                (collection_id,))
            await conn.execute(
                "DELETE FROM collection_documents WHERE collection_id = ?",
                (collection_id,))
            await conn.execute("DELETE FROM collections WHERE id = ?", (collection_id,))
        return True

    # ------------------------------------------------------------ documents
    async def _upsert_document(self, collection_id: str, *, source_type: str,
                               uri: str, title: str, mime: str, content: str,
                               fetched_at: Optional[float] = None,
                               size_bytes: Optional[int] = None,
                               meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        await self.get_collection(collection_id)
        cleaned = (content or "").strip()
        if not cleaned:
            raise CollectionValidationError("document has no indexable text")
        digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
        now = time.time()
        fetched = float(fetched_at or now)
        existing = await self.db.fetchone(
            "SELECT * FROM collection_documents WHERE collection_id = ? AND uri = ?",
            (collection_id, uri))
        if existing and existing["content_sha256"] == digest:
            doc = await self._document_summary(existing["id"])
            return {"status": "unchanged", "document": doc,
                    "chunks": int(doc.get("chunk_count") or 0)}
        chunks = chunk_text(cleaned, size=self.chunk_chars, overlap=self.chunk_overlap)
        if not chunks:
            raise CollectionValidationError("document has no indexable text")
        doc_id = existing["id"] if existing else f"doc_{secrets.token_hex(8)}"
        status = "updated" if existing else "created"
        async with self.db.transaction() as conn:
            if existing:
                await conn.execute(
                    "UPDATE collection_documents SET source_type = ?, title = ?, mime = ?, "
                    "size_bytes = ?, content_sha256 = ?, content = ?, fetched_at = ?, "
                    "updated_at = ?, meta = ? WHERE id = ?",
                    (source_type, title or uri, mime, int(size_bytes if size_bytes is not None
                                                           else len(cleaned.encode("utf-8"))),
                     digest, cleaned, fetched, now,
                     json.dumps(meta or {}, sort_keys=True, default=str), doc_id),
                )
                await conn.execute(
                    "DELETE FROM collection_chunks_fts WHERE document_id = ?", (doc_id,))
                await conn.execute(
                    "DELETE FROM collection_chunks WHERE document_id = ?", (doc_id,))
            else:
                await conn.execute(
                    "INSERT INTO collection_documents "
                    "(id, collection_id, source_type, uri, title, mime, size_bytes, "
                    " content_sha256, content, fetched_at, added_at, updated_at, meta) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (doc_id, collection_id, source_type, uri, title or uri, mime,
                     int(size_bytes if size_bytes is not None
                         else len(cleaned.encode("utf-8"))),
                     digest, cleaned, fetched, now, now,
                     json.dumps(meta or {}, sort_keys=True, default=str)),
                )
            for idx, (start, end, text) in enumerate(chunks):
                chunk_id = f"chk_{secrets.token_hex(8)}"
                chunk_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
                await conn.execute(
                    "INSERT INTO collection_chunks "
                    "(id, collection_id, document_id, chunk_index, text, start_char, "
                    " end_char, chunk_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (chunk_id, collection_id, doc_id, idx, text, start, end, chunk_hash),
                )
                await conn.execute(
                    "INSERT INTO collection_chunks_fts "
                    "(chunk_id, collection_id, document_id, text) VALUES (?, ?, ?, ?)",
                    (chunk_id, collection_id, doc_id, text),
                )
            await conn.execute(
                "UPDATE collections SET updated_at = ? WHERE id = ?", (now, collection_id))
        doc = await self._document_summary(doc_id)
        return {"status": status, "document": doc, "chunks": len(chunks)}

    async def _document_summary(self, document_id: str) -> Dict[str, Any]:
        row = await self.db.fetchone(
            "SELECT d.*, c.name AS collection_name FROM collection_documents d "
            "JOIN collections c ON c.id = d.collection_id WHERE d.id = ?",
            (document_id,))
        if not row:
            raise CollectionNotFound(f"document not found: {document_id}")
        count = await self.db.fetchone(
            "SELECT COUNT(*) AS n FROM collection_chunks WHERE document_id = ?",
            (document_id,))
        return {
            "id": row["id"], "collection_id": row["collection_id"],
            "collection_name": row["collection_name"],
            "source_type": row["source_type"], "uri": row["uri"],
            "title": row["title"] or row["uri"], "mime": row["mime"],
            "size_bytes": row["size_bytes"],
            "content_sha256": row["content_sha256"],
            "fetched_at": row["fetched_at"], "added_at": row["added_at"],
            "updated_at": row["updated_at"],
            "chunk_count": int(count["n"]) if count else 0,
            "source_label": "private",
        }

    async def get_document(self, collection_id: str, document_id: str) -> Dict[str, Any]:
        row = await self.db.fetchone(
            "SELECT * FROM collection_documents WHERE id = ? AND collection_id = ?",
            (document_id, collection_id))
        if not row:
            raise CollectionNotFound(f"document not found: {document_id}")
        out = dict(row)
        try:
            out["meta"] = json.loads(out.get("meta") or "{}")
        except Exception:
            out["meta"] = {}
        out["source_label"] = "private"
        return out

    async def list_documents(self, collection_id: str) -> List[Dict[str, Any]]:
        await self.get_collection(collection_id)
        rows = await self.db.fetchall(
            "SELECT d.id FROM collection_documents d WHERE d.collection_id = ? "
            "ORDER BY d.updated_at DESC", (collection_id,))
        return [await self._document_summary(r["id"]) for r in rows]

    async def delete_document(self, collection_id: str, document_id: str) -> bool:
        await self.get_document(collection_id, document_id)
        async with self.db.transaction() as conn:
            await conn.execute(
                "DELETE FROM collection_chunks_fts WHERE document_id = ? AND collection_id = ?",
                (document_id, collection_id))
            await conn.execute(
                "DELETE FROM collection_chunks WHERE document_id = ? AND collection_id = ?",
                (document_id, collection_id))
            await conn.execute(
                "DELETE FROM collection_documents WHERE id = ? AND collection_id = ?",
                (document_id, collection_id))
            await conn.execute(
                "UPDATE collections SET updated_at = ? WHERE id = ?",
                (time.time(), collection_id))
        return True

    async def ingest_text(self, collection_id: str, text: str, *,
                          title: str = "", uri: Optional[str] = None) -> Dict[str, Any]:
        content = text or ""
        digest = hashlib.sha256(content.strip().encode("utf-8")).hexdigest()
        resolved_uri = uri or f"text://{collection_id}/{digest[:16]}"
        return await self._upsert_document(
            collection_id, source_type="text", uri=resolved_uri,
            title=title or "Pasted note", mime="text/plain", content=content)

    async def ingest_file(self, collection_id: str, path: str) -> Dict[str, Any]:
        resolved, uri = self.resolve_path(path)
        suffix = resolved.suffix.lower()
        if suffix not in TEXT_SUFFIXES:
            raise CollectionValidationError(
                f"unsupported file type '{suffix or 'none'}'; supported: "
                + ", ".join(sorted(TEXT_SUFFIXES)))
        stat = resolved.stat()
        if stat.st_size > self.max_file_bytes:
            raise CollectionValidationError(
                f"file is larger than the {self.max_file_bytes} byte collection limit")
        raw = resolved.read_bytes().decode("utf-8-sig", errors="replace")
        mime = _MIME_BY_SUFFIX.get(suffix, "text/plain")
        title = resolved.stem
        content = raw
        if suffix in (".html", ".htm"):
            content, html_title = html_to_text(raw)
            title = html_title or title
        elif suffix in (".json", ".jsonl"):
            content = json_to_text(raw)
        return await self._upsert_document(
            collection_id, source_type="file", uri=uri, title=title, mime=mime,
            content=content, fetched_at=stat.st_mtime, size_bytes=stat.st_size,
            meta={"suffix": suffix})

    async def ingest_url(self, collection_id: str, url: str, *,
                         title: str = "") -> Dict[str, Any]:
        clean = (url or "").strip()
        if not clean.startswith(("http://", "https://")):
            raise CollectionValidationError("url must start with http:// or https://")
        if self.scraper is None:
            raise CollectionValidationError("URL ingestion requires a scraping client")
        page = await self.scraper(clean)
        content = str(page.get("content") or "").strip()
        if not content:
            raise CollectionValidationError("fetched page had no readable content")
        page_title = title or str(page.get("title") or clean)
        return await self._upsert_document(
            collection_id, source_type="url", uri=clean, title=page_title,
            mime="text/markdown", content=content,
            meta={"status_code": page.get("status_code")})

    # --------------------------------------------------------------- search
    def _match_query(self, query: str) -> Tuple[str, List[str]]:
        tokens: List[str] = []
        for tok in _TOKEN_RE.findall((query or "").lower()):
            if len(tok) < 2 or tok in tokens:
                continue
            tokens.append(tok[:48])
            if len(tokens) >= 12:
                break
        if not tokens:
            return "", []
        match = " OR ".join(f'"{tok}"*' for tok in tokens)
        return match, tokens

    async def search(self, query: str, *, collection_ids: Optional[List[str]] = None,
                     limit: int = 10) -> List[Dict[str, Any]]:
        match, tokens = self._match_query(query)
        if not match:
            return []
        limit = max(1, min(int(limit or 10), self.max_search_results))
        params: List[Any] = [match]
        filter_sql = ""
        ids = [str(c) for c in (collection_ids or []) if c]
        if ids:
            placeholders = ",".join("?" for _ in ids)
            filter_sql = f" AND f.collection_id IN ({placeholders})"
            params.extend(ids)
        params.append(limit)
        sql = (
            "SELECT f.chunk_id, f.collection_id, f.document_id, c.text, c.chunk_index, "
            " c.start_char, c.end_char, d.title, d.uri, d.source_type, "
            " d.content_sha256, d.fetched_at, col.name AS collection_name, "
            " bm25(collection_chunks_fts) AS rank "
            "FROM collection_chunks_fts f "
            "JOIN collection_chunks c ON c.id = f.chunk_id "
            "JOIN collection_documents d ON d.id = f.document_id "
            "JOIN collections col ON col.id = f.collection_id "
            "WHERE collection_chunks_fts MATCH ?" + filter_sql +
            " ORDER BY rank LIMIT ?"
        )
        try:
            rows = await self.db.fetchall(sql, tuple(params))
        except Exception:
            rows = await self._fallback_search(tokens, ids, limit)
        hits: List[Dict[str, Any]] = []
        for row in rows:
            rank = row.get("rank")
            score = round(-float(rank), 6) if rank is not None else 0.0
            text = row.get("text") or ""
            hits.append({
                "chunk_id": row.get("chunk_id", ""),
                "collection_id": row.get("collection_id", ""),
                "collection_name": row.get("collection_name", ""),
                "document_id": row.get("document_id", ""),
                "title": row.get("title") or row.get("uri") or "",
                "uri": row.get("uri", ""),
                "source_type": row.get("source_type", ""),
                "source_label": "private",
                "text": text,
                "snippet": text[:600],
                "chunk_index": int(row.get("chunk_index") or 0),
                "start_char": int(row.get("start_char") or 0),
                "end_char": int(row.get("end_char") or 0),
                "content_sha256": row.get("content_sha256", ""),
                "fetched_at": row.get("fetched_at"),
                "score": score,
            })
        return hits

    async def _fallback_search(self, tokens: List[str], ids: List[str],
                               limit: int) -> List[Dict[str, Any]]:
        params: List[Any] = []
        clauses: List[str] = []
        for tok in tokens[:8]:
            clauses.append("(LOWER(c.text) LIKE ?)")
            params.append(f"%{tok}%")
        if not clauses:
            return []
        where = " OR ".join(clauses)
        filter_sql = ""
        if ids:
            placeholders = ",".join("?" for _ in ids)
            filter_sql = f" AND c.collection_id IN ({placeholders})"
            params.extend(ids)
        params.append(limit)
        sql = (
            "SELECT c.id AS chunk_id, c.collection_id, c.document_id, c.text, "
            " c.chunk_index, c.start_char, c.end_char, d.title, d.uri, d.source_type, "
            " d.content_sha256, d.fetched_at, col.name AS collection_name, 0.0 AS rank "
            "FROM collection_chunks c "
            "JOIN collection_documents d ON d.id = c.document_id "
            "JOIN collections col ON col.id = c.collection_id "
            f"WHERE ({where}){filter_sql} ORDER BY d.updated_at DESC LIMIT ?"
        )
        return await self.db.fetchall(sql, tuple(params))
