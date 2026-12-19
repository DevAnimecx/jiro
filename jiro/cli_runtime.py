"""Lightweight in-process runtime for one-shot CLI commands.

Historically every CLI command that needed search, scrape, social or admin
functionality booted the full FastAPI application through Starlette's
``TestClient``. That pulled in the web stack and ran the full server lifespan
(database, cache, memory stack, task runtime, MCP server, canary, ...) for a
single request.

This module builds only the pieces a command actually needs, calls the
underlying services directly, and always closes the resources it opened. It
preserves the HTTP response shape the CLI already consumes (``status_code``,
``text``, ``json()``) so commands keep their existing output and exit-code
contracts.
"""

from __future__ import annotations

import json
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any, Dict, Optional

EXIT_OK = 0


def quiet_settings(settings: Any) -> Any:
    """Silence logging and disable auth for in-process one-shot CLI work."""
    settings.raw["logging"]["level"] = "critical"
    settings.raw["logging"]["file"] = ""
    settings.raw["auth"]["enabled"] = False
    return settings


class LocalResponse:
    """Minimal response object matching the attributes the CLI reads."""

    __slots__ = ("status_code", "text", "_payload", "media_type")

    def __init__(self, status_code: int = 200, payload: Any = None, *,
                 text: Optional[str] = None,
                 media_type: str = "application/json") -> None:
        self.status_code = status_code
        self.media_type = media_type
        self._payload = payload
        if text is not None:
            self.text = text
        elif payload is None:
            self.text = ""
        elif isinstance(payload, str):
            self.text = payload
        else:
            try:
                self.text = json.dumps(payload, default=str)
            except Exception:
                self.text = str(payload)

    def json(self) -> Any:
        if self._payload is not None:
            return self._payload
        return json.loads(self.text)


class LocalHTTPException(Exception):
    """Mirror of FastAPI's HTTPException for the direct runtime."""

    def __init__(self, status_code: int, detail: Any) -> None:
        super().__init__(str(detail))
        self.status_code = status_code
        self.detail = detail


def _validation_error(loc: list[Any], msg: str, type_: str = "value_error",
                      input_: Any = None) -> Dict[str, Any]:
    return {"type": type_, "loc": loc, "msg": msg, "input": input_}


def _validation_response(errors: list[Dict[str, Any]]) -> LocalResponse:
    return LocalResponse(422, {"detail": errors})


def _search_key_request(params: Dict[str, Any]) -> Optional[SimpleNamespace]:
    """Build the fields needed for a cache key without importing pydantic.

    The cache fast path only needs a request-shaped object. Using a namespace
    here keeps a warm CLI search from paying for ``jiro.models`` (pydantic and
    every request/response model) before it knows the cache missed.
    """
    q = params.get("q")
    if not isinstance(q, str) or not q.strip():
        return None
    try:
        num = max(1, min(int(params.get("num", 10)), 100))
    except (TypeError, ValueError):
        return None
    raw_engine = params.get("engine", "google")
    if not isinstance(raw_engine, str):
        return None
    return SimpleNamespace(
        q=q,
        engine=raw_engine.strip().lower(),
        type=params.get("type", "web"),
        num=num,
        start=params.get("start", 0),
        location=params.get("location", "us"),
        language=params.get("language", "en"),
        safe=params.get("safe", "off"),
        time_range=params.get("time_range", "any"),
        device=params.get("device", "desktop"),
        gl=params.get("gl", "us"),
        hl=params.get("hl", "en"),
        mode=str(params.get("mode", "auto") or "auto").strip().lower(),
        depth=params.get("depth", "basic"),
        include_domains=params.get("include_domains") or None,
        exclude_domains=params.get("exclude_domains") or None,
        start_date=params.get("start_date") or None,
        end_date=params.get("end_date") or None,
        category=params.get("category") or None,
    )


def cached_search_json(config: Optional[str],
                       params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Synchronously serve an exact SQLite search-cache hit for the CLI.

    The async runtime still handles misses and every non-fast-path command.
    Reading the one cache row directly avoids importing asyncio, Rich and the
    HTTP/engine stack for the common ``jiro search ... --json`` warm call.
    Returns ``None`` on any miss or mismatch so the normal path validates and
    reports errors identically.
    """
    import sqlite3
    from pathlib import Path

    from jiro.cache import CacheManager, search_cache_key
    from jiro.config import Settings

    started = time.perf_counter()
    settings = Settings.load(config)
    if settings.cache_type != "sqlite":
        return None
    req = _search_key_request(params)
    if req is None:
        return None
    db_path = Path(settings.db_path)
    if not db_path.exists():
        return None
    key = search_cache_key(CacheManager(), req)
    conn = None
    try:
        conn = sqlite3.connect(str(db_path), timeout=2)
        row = conn.execute(
            "SELECT payload FROM cache WHERE key = ? AND expires_at > ?",
            (key, time.time()),
        ).fetchone()
        if row is None:
            return None
        data = json.loads(row[0])
        if not isinstance(data, dict):
            return None
        meta = dict(data.get("search_metadata") or {})
        meta["cached"] = True
        requested = req.engine
        served = meta.get("engine")
        substituted = served != requested
        meta["engine_requested"] = requested
        meta["engine_substituted"] = substituted
        meta["status"] = "partial" if substituted else "success"
        latency_ms = (time.perf_counter() - started) * 1000
        meta["latency_ms"] = round(latency_ms, 1)
        data["search_metadata"] = meta
        query = req.q if settings.log_queries() else None
        try:
            conn.execute(
                "INSERT INTO usage (ts, key_id, endpoint, engine, query, status,"
                " latency_ms, tokens_in, tokens_out, cached)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (time.time(), None, "/search", requested, query, 200,
                 latency_ms, 0, 0, 1),
            )
            conn.commit()
        except sqlite3.Error:
            pass
        return data
    except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError):
        return None
    finally:
        if conn is not None:
            conn.close()


def _internal_error() -> LocalResponse:
    return LocalResponse(500, {
        "error": "internal server error",
        "error_code": "internal_error",
    })


def _error_response(exc: Exception) -> LocalResponse:
    """Convert known application exceptions to the API's JSON error shape."""
    from jiro.errors import JiroError

    if isinstance(exc, JiroError):
        return LocalResponse(exc.status_code, exc.to_dict())
    if isinstance(exc, LocalHTTPException):
        return LocalResponse(exc.status_code, {"detail": exc.detail})
    from pydantic import ValidationError

    if isinstance(exc, ValidationError):
        return LocalResponse(422, {"detail": exc.errors()})
    raise exc


def _scrape_for_agent(client: Any):
    """Adapter so the Agent can scrape pages through the shared HTTP client."""

    async def _scrape(url: str) -> dict:
        from jiro.extract import scrape_url
        return await scrape_url(url, client, fmt="markdown", include_metadata=False)

    return _scrape


class CLIRuntime:
    """Direct service facade for CLI commands."""

    def __init__(self, settings: Any, *, db: Any, cache: Any,
                 client: Any = None) -> None:
        self.settings = settings
        self.db = db
        self.cache = cache
        self._client = client
        self._orchestrator: Any = None
        self._llm: Any = None
        self._agent: Any = None
        self._graph_service: Any = None
        self._collections: Any = None
        self._receipts_store: Any = None
        self._ledger: Any = None
        self._receipts: Any = None

    # ------------------------------------------------------------- resources
    @property
    def client(self) -> Any:
        """Create the HTTP client on first actual network use.

        A cache hit (search/scrape) never needs curl_cffi/httpx or a connection
        pool, so importing and constructing the full SCRAPING stack up front
        paid ~0.5s for nothing on the hot cached path.
        """
        if self._client is None:
            from jiro.scraping.client import ScrapingClient

            self._client = ScrapingClient(self.settings)
        return self._client

    async def aclose(self) -> None:
        client = self._client
        self._client = None
        if client is not None:
            try:
                await client.close()
            except Exception:
                pass

    @property
    def orchestrator(self) -> Any:
        if self._orchestrator is None:
            from jiro.scraping.engines import SearchOrchestrator

            semantic = None
            if self.settings.get("cache.semantic", False):
                from jiro.semantic import SemanticCache
                semantic = SemanticCache(self.settings, self.db, cache=self.cache)
            self._orchestrator = SearchOrchestrator(
                self.settings, self.client, self.cache, semantic=semantic,
            )
        return self._orchestrator

    @property
    def llm(self) -> Any:
        if self._llm is None:
            from jiro.ai.llm import LLM
            self._llm = LLM(self.settings)
        return self._llm

    @property
    def agent(self) -> Any:
        if self._agent is None:
            from jiro.ai.agent import Agent
            self._agent = Agent(
                self.settings, self.orchestrator,
                _scrape_for_agent(self.client), self.llm,
            )
        return self._agent

    @property
    def graph_service(self) -> Any:
        if self._graph_service is None:
            from jiro.graph.service import GraphService
            self._graph_service = GraphService(
                self.settings, self.orchestrator, self.client, self.cache,
            )
        return self._graph_service

    # ------------------------------------------------- 0.6.3 Receipts / collections
    @property
    def collections(self) -> Any:
        if self._collections is None:
            from jiro.collections import CollectionsService

            async def _lazy_scrape(url: str) -> dict:
                return await _scrape_for_agent(self.client)(url)

            self._collections = CollectionsService(
                self.db, self.settings, scraper=_lazy_scrape,
            )
        return self._collections

    @property
    def receipts_store(self) -> Any:
        if self._receipts_store is None:
            from jiro.receipts import ReceiptsStore

            self._receipts_store = ReceiptsStore(self.db)
        return self._receipts_store

    @property
    def ledger(self) -> Any:
        if self._ledger is None:
            from jiro.receipts import ProvenanceLedger

            retention = str((getattr(self.settings, "receipts", None) or {}).get(
                "ledger_retention", "indefinite"))
            self._ledger = ProvenanceLedger(self.db, retention=retention)
        return self._ledger

    @property
    def receipts(self) -> Any:
        if self._receipts is None:
            from jiro.receipts import ReceiptsService

            self._receipts = ReceiptsService(
                self.settings, agent=self.agent, orchestrator=self.orchestrator,
                db=self.db, store=self.receipts_store, ledger=self.ledger,
                collections=self.collections,
            )
        return self._receipts

    async def _record_usage(self, endpoint: str, *, status: int = 200,
                            latency_ms: float = 0.0, engine: Optional[str] = None,
                            query: Optional[str] = None, cached: bool = False,
                            tokens: Optional[Dict[str, int]] = None) -> None:
        try:
            q = query if self.settings.log_queries() else None
            await self.db.usage_add(
                key_id=None, endpoint=endpoint, engine=engine, query=q,
                status=status, latency_ms=latency_ms, cached=cached,
                tokens_in=(tokens or {}).get("in", 0),
                tokens_out=(tokens or {}).get("out", 0),
            )
        except Exception:
            pass

    # ---------------------------------------------------------------- search
    async def search_get(self, params: Dict[str, Any], *,
                         fresh: bool = False) -> LocalResponse:
        started = time.perf_counter()

        # Fast cached path before importing pydantic/models: a warm search
        # needs neither validation models nor the engine/HTTP stack. The raw
        # params mirror SearchRequest's defaults for the fields in the cache
        # key; any mismatch simply falls through to the full path below.
        parallel = bool(params.get("parallel", False))
        mode_raw = params.get("mode", "auto")
        mode = mode_raw.strip().lower() if isinstance(mode_raw, str) else ""
        if not fresh and not parallel and mode != "hybrid":
            key_req = _search_key_request(params)
            if key_req is not None:
                cached_data = await self._cached_search(key_req)
                if cached_data is not None:
                    latency_ms = (time.perf_counter() - started) * 1000
                    cached_data["search_metadata"]["latency_ms"] = round(latency_ms, 1)
                    await self._record_usage(
                        "/search", status=200, latency_ms=latency_ms,
                        engine=key_req.engine, query=key_req.q, cached=True)
                    return LocalResponse(200, cached_data)

        from pydantic import ValidationError

        from jiro.errors import EngineError, JiroError
        from jiro.models import SearchRequest

        try:
            req = SearchRequest(
                q=params.get("q"),
                engine=params.get("engine", "google"),
                type=params.get("type", "web"),
                location=params.get("location", "us"),
                language=params.get("language", "en"),
                num=params.get("num", 10),
                start=params.get("start", 0),
                safe=params.get("safe", "off"),
                time_range=params.get("time_range", "any"),
                device=params.get("device", "desktop"),
                gl=params.get("gl", "us"),
                hl=params.get("hl", "en"),
                fresh=fresh,
                mode=params.get("mode", "auto"),
                depth=params.get("depth", "basic"),
                include_domains=params.get("include_domains") or None,
                exclude_domains=params.get("exclude_domains") or None,
                start_date=params.get("start_date") or None,
                end_date=params.get("end_date") or None,
                category=params.get("category") or None,
                highlights=bool(params.get("highlights", False)),
                include_answer=params.get("include_answer") or None,
                parallel=bool(params.get("parallel", False)),
                num_engines=params.get("num_engines", 3),
            )
        except ValidationError as exc:
            return _validation_response(exc.errors())

        # Fast cached path: an exact cache hit needs neither the engine stack
        # nor any network client. SearchOrchestrator imports every parser,
        # curl_cffi, httpx and asyncio, which used to add ~1.6s to every cached
        # CLI search before the cache was even consulted.
        if not fresh and not req.parallel and getattr(req, "mode", "auto") != "hybrid":
            cached_data = await self._cached_search(req)
            if cached_data is not None:
                latency_ms = (time.perf_counter() - started) * 1000
                cached_data["search_metadata"]["latency_ms"] = round(latency_ms, 1)
                await self._record_usage(
                    "/search", status=200, latency_ms=latency_ms,
                    engine=req.engine, query=req.q, cached=True)
                return LocalResponse(200, cached_data)

        try:
            if req.parallel:
                result = await self.orchestrator.search_parallel(
                    req, fresh=fresh, num_engines=req.num_engines)
            else:
                result = await self.orchestrator.search(req, fresh=fresh)
        except EngineError as exc:
            latency_ms = (time.perf_counter() - started) * 1000
            await self._record_usage(
                "/search", status=exc.status_code, latency_ms=latency_ms,
                engine=req.engine, query=req.q)
            return _error_response(exc)
        except JiroError as exc:
            return _error_response(exc)
        except Exception:
            return _internal_error()

        latency_ms = (time.perf_counter() - started) * 1000
        await self._record_usage(
            "/search", status=200, latency_ms=latency_ms,
            engine=result.search_metadata.get("engine"), query=req.q,
            cached=result.search_metadata.get("cached", False))
        result.search_metadata["latency_ms"] = round(latency_ms, 1)
        return LocalResponse(200, result.model_dump())

    async def _cached_search(self, req: Any) -> Optional[Dict[str, Any]]:
        """Return a normalized cached SearchResponse payload, if present."""
        from jiro.cache import search_cache_key

        key = search_cache_key(self.cache, req)
        cached = await self.cache.get(key)
        if cached is None:
            return None
        data = dict(cached)
        meta = dict(data.get("search_metadata") or {})
        meta["cached"] = True
        requested = req.engine
        served = meta.get("engine")
        substituted = served != requested
        meta["engine_requested"] = requested
        meta["engine_substituted"] = substituted
        meta["status"] = "partial" if substituted else "success"
        data["search_metadata"] = meta
        return data

    # ---------------------------------------------------------------- scrape
    async def scrape(self, payload: Dict[str, Any]) -> LocalResponse:
        from jiro.errors import JiroError, ScrapeError

        started = time.perf_counter()
        url = payload.get("url")
        fmt = str(payload.get("format", "markdown") or "").strip().lower()
        if not isinstance(url, str) or not url:
            return _validation_response([_validation_error(
                ["body", "url"], "Field required", "missing", url)])
        if fmt not in ("markdown", "text", "html", "json"):
            return _validation_response([_validation_error(
                ["body", "format"],
                "Value error, format must be one of: markdown, text, html, json", input_=fmt)])
        include_metadata = bool(payload.get("include_metadata", True))
        include_structured = bool(payload.get("include_structured", False))

        if not url.startswith(("http://", "https://")):
            return _error_response(ScrapeError(
                "url must start with http:// or https://", status_code=422))

        try:
            cache_key = self.cache.make_key("scrape", url, fmt, include_metadata)
            cached = await self.cache.get(cache_key)
            if cached is not None:
                data = dict(cached)
                data["cached"] = True
            else:
                html, response = await self.client.get(url, engine="scrape", raw=True)
                from jiro.extract import scrape_url
                data = await scrape_url(
                    url, self.client, fmt=fmt,
                    include_metadata=include_metadata,
                    include_structured=include_structured,
                    html=html, response=response)
                data["cached"] = False
                await self.cache.put(cache_key, data, engine="scrape", kind="scrape")
        except JiroError as exc:
            return _error_response(exc)
        except Exception as exc:
            from jiro.errors import ScrapeError as _ScrapeError
            if isinstance(exc, _ScrapeError):
                return _error_response(exc)
            return _internal_error()

        data["time_taken"] = round(time.perf_counter() - started, 3)
        await self._record_usage(
            "/scrape", status=200,
            latency_ms=(time.perf_counter() - started) * 1000,
            query=url, cached=bool(data.get("cached", False)))
        return LocalResponse(200, data)

    # ---------------------------------------------------------------- AI ask
    async def ai_search(self, query: str, max_sources: int = 5) -> LocalResponse:
        started = time.perf_counter()
        errors: list[Dict[str, Any]] = []
        if not isinstance(query, str) or not query:
            errors.append(_validation_error(
                ["body", "query"],
                "String should have at least 1 character", "string_too_short", query))
        if not isinstance(max_sources, int) or isinstance(max_sources, bool):
            errors.append(_validation_error(
                ["body", "max_sources"], "Input should be a valid integer",
                "int_parsing", max_sources))
        elif max_sources < 1 or max_sources > 20:
            errors.append(_validation_error(
                ["body", "max_sources"],
                "Input should be between 1 and 20", "value_error", max_sources))
        if errors:
            return _validation_response(errors)

        try:
            result = await self.agent.research(query, max_sources=max_sources)
        except Exception as exc:
            from jiro.errors import JiroError
            if isinstance(exc, JiroError):
                return _error_response(exc)
            return _internal_error()

        latency_ms = (time.perf_counter() - started) * 1000
        await self._record_usage(
            "/ai/search", status=200, latency_ms=latency_ms, query=query,
            tokens={"in": 0, "out": len(result.get("answer", "")) // 4})
        result["time_taken"] = round(latency_ms / 1000, 3)
        return LocalResponse(200, result)

    # ---------------------------------------------------------------- admin
    async def create_key(self, name: str, role: str = "user",
                         rate_limit_rpm: int = 0) -> LocalResponse:
        import hashlib
        import secrets
        import uuid

        errors: list[Dict[str, Any]] = []
        if not isinstance(name, str) or not (1 <= len(name) <= 128):
            errors.append(_validation_error(
                ["body", "name"],
                "String should have between 1 and 128 characters", input_=name))
        if not isinstance(rate_limit_rpm, int) or isinstance(rate_limit_rpm, bool):
            errors.append(_validation_error(
                ["body", "rate_limit_rpm"], "Input should be a valid integer",
                "int_parsing", rate_limit_rpm))
        elif rate_limit_rpm < 0:
            errors.append(_validation_error(
                ["body", "rate_limit_rpm"],
                "Input should be greater than or equal to 0", "greater_than_equal",
                rate_limit_rpm))
        if errors:
            return _validation_response(errors)

        effective_role = role if role in ("admin", "user") else "user"
        api_key = "jsk_" + secrets.token_hex(16)
        key_id = "key_" + uuid.uuid4().hex[:16]
        scopes = ["search", "scrape", "ai"]
        await self.db.key_create(
            key_id=key_id, name=name,
            key_hash=hashlib.sha256(api_key.encode("utf-8")).hexdigest(),
            prefix=api_key[: len("jsk_") + 8], role=effective_role,
            scopes=scopes, rate_limit_rpm=rate_limit_rpm,
        )
        return LocalResponse(200, {
            "id": key_id, "api_key": api_key,
            "name": name, "role": effective_role,
        })

    async def list_keys(self) -> LocalResponse:
        keys = await self.db.key_list(include_revoked=False)
        out = []
        for key in keys:
            out.append({
                "id": key["id"],
                "name": key["name"],
                "key_prefix": key["key_prefix"],
                "role": key["role"],
                "scopes": key["scopes"],
                "rate_limit_rpm": key["rate_limit_rpm"],
                "created_at": time.strftime(
                    "%Y-%m-%dT%H:%M:%SZ", time.gmtime(key["created_at"])),
                "revoked": bool(key["revoked"]),
                "last_used_at": (
                    time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(key["last_used_at"]))
                    if key.get("last_used_at") else None
                ),
            })
        return LocalResponse(200, out)

    async def revoke_key(self, key_id: str) -> LocalResponse:
        await self.db.key_revoke(key_id)
        return LocalResponse(200, {"id": key_id, "revoked": True})

    async def usage(self, days: int = 7) -> LocalResponse:
        errors: list[Dict[str, Any]] = []
        if not isinstance(days, int) or isinstance(days, bool):
            errors.append(_validation_error(
                ["query", "days"], "Input should be a valid integer",
                "int_parsing", days))
        elif days < 1 or days > 365:
            errors.append(_validation_error(
                ["query", "days"],
                "Input should be between 1 and 365", "value_error", days))
        if errors:
            return _validation_response(errors)
        since = time.time() - days * 86400
        summary = await self.db.usage_summary(key_id=None, since=since)
        summary["since_days"] = days
        return LocalResponse(200, summary)

    # --------------------------------------------------------------- social
    async def social_scrape(self, payload: Dict[str, Any]) -> LocalResponse:
        from jiro.errors import EngineBlockedError, EngineError
        from jiro.scraping.social import (
            AuthRequiredError,
            NotFoundError,
            RateLimitError,
            SocialScrapeError,
            parse_social_url,
            registry,
        )
        from jiro.scraping.social.actions import (
            SocialActionError,
            execute_social_action,
        )
        from jiro.scraping.social.self_healing import (
            EngineBlockedError as HealBlockedError,
        )
        from jiro.security import async_validate_target_url

        started = time.perf_counter()
        url = payload.get("url") or ""
        platform = payload.get("platform")
        action = payload.get("action")
        identifier = payload.get("identifier")
        limit = payload.get("limit", 20)
        errors: list[Dict[str, Any]] = []
        if not isinstance(url, str):
            errors.append(_validation_error(
                ["body", "url"], "Input should be a valid string", "string_type", url))
        if not isinstance(limit, int) or isinstance(limit, bool):
            errors.append(_validation_error(
                ["body", "limit"], "Input should be a valid integer",
                "int_parsing", limit))
        elif limit < 1 or limit > 100:
            errors.append(_validation_error(
                ["body", "limit"], "Input should be between 1 and 100",
                "value_error", limit))
        if errors:
            return _validation_response(errors)

        parsed: Dict[str, Any] = {}
        if not platform:
            if not url:
                return LocalResponse(400, {
                    "detail": "url is required when platform is not specified"})
            parsed = parse_social_url(url)
            platform = parsed.get("platform")
            if not platform:
                return LocalResponse(400, {"detail": "Could not detect platform from URL"})

        if url and "://" in url:
            try:
                await async_validate_target_url(url)
            except Exception:
                return LocalResponse(400, {"detail": "Invalid URL"})

        if not url and identifier and platform:
            url = identifier

        try:
            try:
                scraper = registry.get_instance(platform, self.client, self.settings)
            except LocalHTTPException:
                raise
            except ValueError as exc:
                raise LocalHTTPException(400, str(exc)) from exc
            except Exception as exc:
                raise LocalHTTPException(
                    400, f"Unsupported platform: {platform}") from exc

            if not action:
                if not parsed and url:
                    parsed = parse_social_url(url)
                action = parsed.get("action") or "post"

            response = await execute_social_action(
                scraper, platform, url, action, identifier, limit)
        except LocalHTTPException as exc:
            return _error_response(exc)
        except SocialActionError as exc:
            return LocalResponse(exc.status_code, {"detail": exc.detail})
        except RateLimitError as exc:
            return LocalResponse(429, {"detail": f"Rate limited by {exc.platform}"})
        except AuthRequiredError as exc:
            return LocalResponse(401, {
                "detail": f"Authentication required for {exc.platform}"})
        except NotFoundError as exc:
            return LocalResponse(404, {
                "detail": f"Content not found on {exc.platform}"})
        except SocialScrapeError:
            return LocalResponse(502, {"detail": "Scraping failed"})
        except NotImplementedError as exc:
            return LocalResponse(501, {"detail": str(exc)})
        except Exception as exc:
            if isinstance(exc, (EngineBlockedError, HealBlockedError)):
                return LocalResponse(429, {
                    "detail": f"Scraping blocked by {platform} (rate-limited or bot wall)"})
            if isinstance(exc, EngineError):
                code = getattr(exc, "status_code", 502)
                if code not in (429, 502, 504):
                    code = 502
                return LocalResponse(code, {
                    "detail": f"Upstream request failed on {platform}"})
            detail = (str(exc).strip().splitlines()[0][:200]
                      if str(exc).strip() else "Scraping failed")
            return LocalResponse(502, {"detail": f"Scraping failed: {detail}"})

        latency_ms = (time.perf_counter() - started) * 1000
        await self._record_usage("/social", status=200, latency_ms=latency_ms)
        response["latency_ms"] = round(latency_ms, 1)
        return LocalResponse(200, response)

    async def social_search(self, payload: Dict[str, Any]) -> LocalResponse:
        from jiro.errors import EngineBlockedError, EngineError
        from jiro.scraping.social import (
            AuthRequiredError,
            NotFoundError,
            RateLimitError,
            SocialScrapeError,
            registry,
        )
        from jiro.scraping.social.actions import normalize_post
        from jiro.scraping.social.self_healing import (
            EngineBlockedError as HealBlockedError,
        )

        started = time.perf_counter()
        query = payload.get("query")
        platform = payload.get("platform")
        limit = payload.get("limit", 25)
        extra_params = payload.get("extra_params") or {}
        errors: list[Dict[str, Any]] = []
        if not isinstance(query, str) or not (1 <= len(query) <= 500):
            errors.append(_validation_error(
                ["body", "query"],
                "String should have between 1 and 500 characters", input_=query))
        if not isinstance(platform, str):
            errors.append(_validation_error(
                ["body", "platform"], "Field required", "missing", platform))
        if not isinstance(limit, int) or isinstance(limit, bool):
            errors.append(_validation_error(
                ["body", "limit"], "Input should be a valid integer",
                "int_parsing", limit))
        elif limit < 1 or limit > 100:
            errors.append(_validation_error(
                ["body", "limit"], "Input should be between 1 and 100",
                "value_error", limit))
        if not isinstance(extra_params, dict):
            errors.append(_validation_error(
                ["body", "extra_params"], "Input should be a valid dictionary",
                "dict_type", extra_params))
        if errors:
            return _validation_response(errors)

        try:
            try:
                scraper = registry.get_instance(platform, self.client, self.settings)
            except ValueError as exc:
                raise LocalHTTPException(400, str(exc)) from exc
            except Exception as exc:
                raise LocalHTTPException(
                    400, f"Unsupported platform: {platform}") from exc

            if not hasattr(scraper, "search") or not callable(getattr(scraper, "search")):
                raise LocalHTTPException(
                    400, f"Platform {platform} does not support search")

            results = await scraper.search(query, limit=limit, **extra_params)
            response = {
                "platform": platform,
                "query": query,
                "results": [normalize_post(p) for p in results],
                "total": len(results),
            }
        except LocalHTTPException as exc:
            return _error_response(exc)
        except RateLimitError as exc:
            return LocalResponse(429, {"detail": f"Rate limited by {exc.platform}"})
        except AuthRequiredError as exc:
            return LocalResponse(401, {
                "detail": f"Authentication required for {exc.platform}"})
        except NotFoundError as exc:
            return LocalResponse(404, {
                "detail": f"Content not found on {exc.platform}"})
        except NotImplementedError as exc:
            return LocalResponse(501, {"detail": str(exc)})
        except SocialScrapeError as exc:
            return LocalResponse(502, {
                "detail": f"Search failed: {str(exc)[:200]}"})
        except Exception as exc:
            if isinstance(exc, (EngineBlockedError, HealBlockedError)):
                return LocalResponse(429, {
                    "detail": f"Search blocked by {platform} (rate-limited or bot wall)"})
            if isinstance(exc, EngineError):
                code = getattr(exc, "status_code", 502)
                if code not in (429, 502, 504):
                    code = 502
                return LocalResponse(code, {
                    "detail": f"Search failed on {platform}: upstream request error"})
            detail = (str(exc).strip().splitlines()[0][:200]
                      if str(exc).strip() else "Search failed")
            return LocalResponse(502, {"detail": f"Search failed: {detail}"})

        latency_ms = (time.perf_counter() - started) * 1000
        await self._record_usage("/social/search", status=200, latency_ms=latency_ms)
        response["latency_ms"] = round(latency_ms, 1)
        return LocalResponse(200, response)

    async def social_platforms(self) -> LocalResponse:
        from jiro.scraping.social_catalog import social_platforms
        return LocalResponse(200, social_platforms())

    async def social_search_everywhere(self, payload: Dict[str, Any]) -> LocalResponse:
        import asyncio

        from jiro.scraping.social import registry
        from jiro.scraping.social.actions import normalize_post

        started = time.perf_counter()
        query = payload.get("query")
        limit = payload.get("limit", 10)
        platforms = payload.get("platforms")
        errors: list[Dict[str, Any]] = []
        if not isinstance(query, str) or not (1 <= len(query) <= 500):
            errors.append(_validation_error(
                ["body", "query"],
                "String should have between 1 and 500 characters", input_=query))
        if not isinstance(limit, int) or isinstance(limit, bool):
            errors.append(_validation_error(
                ["body", "limit"], "Input should be a valid integer",
                "int_parsing", limit))
        elif limit < 1 or limit > 50:
            errors.append(_validation_error(
                ["body", "limit"], "Input should be between 1 and 50",
                "value_error", limit))
        if platforms is not None and not isinstance(platforms, list):
            errors.append(_validation_error(
                ["body", "platforms"], "Input should be a valid list",
                "list_type", platforms))
        if errors:
            return _validation_response(errors)

        if platforms:
            selected = platforms
        else:
            selected = [p["platform"] for p in registry.list_platforms()
                        if p["platform"] != "hackernews"]

        async def search_platform(platform: str) -> list[Dict[str, Any]]:
            try:
                scraper = registry.get_instance(platform, self.client, self.settings)
                if not hasattr(scraper, "search") or not callable(
                        getattr(scraper, "search")):
                    return []
                results = await scraper.search(query, limit=limit)
                return [normalize_post(p) for p in results]
            except Exception:
                return []

        all_results = await asyncio.gather(
            *[search_platform(platform) for platform in selected])

        seen_urls: set[str] = set()
        merged: list[Dict[str, Any]] = []
        for platform_results in all_results:
            for result in platform_results:
                url = result.get("url", "")
                if url and url not in seen_urls:
                    seen_urls.add(url)
                    merged.append(result)

        def engagement_score(result: Dict[str, Any]) -> int:
            data = result.get("data") or {}
            eng = data.get("engagement", {}) if isinstance(data, dict) else {}
            if not isinstance(eng, dict):
                return 0
            return sum(v for v in eng.values() if isinstance(v, (int, float)))

        merged.sort(key=engagement_score, reverse=True)
        merged = merged[:limit]

        latency_ms = (time.perf_counter() - started) * 1000
        await self._record_usage(
            "/social/search/everywhere", status=200, latency_ms=latency_ms)
        return LocalResponse(200, {
            "query": query,
            "platforms_searched": selected,
            "results": merged,
            "total": len(merged),
            "latency_ms": round(latency_ms, 1),
        })

    async def social_batch(self, payload: Dict[str, Any]) -> LocalResponse:
        import asyncio

        from jiro.errors import EngineBlockedError, EngineError
        from jiro.scraping.social import (
            AuthRequiredError,
            NotFoundError,
            RateLimitError,
            parse_social_url,
            registry,
        )
        from jiro.scraping.social.actions import (
            SocialActionError,
            execute_social_action,
        )
        from jiro.scraping.social.self_healing import (
            EngineBlockedError as HealBlockedError,
        )
        from jiro.security import async_validate_target_url

        started = time.perf_counter()
        urls = payload.get("urls")
        parallel = bool(payload.get("parallel", True))
        max_concurrent = payload.get("max_concurrent", 5)
        errors: list[Dict[str, Any]] = []
        if not isinstance(urls, list):
            errors.append(_validation_error(
                ["body", "urls"], "Input should be a valid list", "list_type", urls))
        elif not urls:
            errors.append(_validation_error(
                ["body", "urls"],
                "List should have at least 1 item after validation", "too_short", urls))
        elif len(urls) > 10:
            errors.append(_validation_error(
                ["body", "urls"],
                "List should have at most 10 items after validation", "too_long", urls))
        elif not all(isinstance(u, str) for u in urls):
            errors.append(_validation_error(
                ["body", "urls"], "Input should be valid strings", "string_type", urls))
        if not isinstance(max_concurrent, int) or max_concurrent < 1:
            errors.append(_validation_error(
                ["body", "max_concurrent"], "Input should be a valid integer",
                "int_parsing", max_concurrent))
        if errors:
            return _validation_response(errors)

        async def scrape_one(url: str) -> Dict[str, Any]:
            try:
                try:
                    await async_validate_target_url(url)
                except Exception:
                    return {"url": url, "error": "Invalid URL", "status": "failed"}
                parsed = parse_social_url(url)
                platform = parsed.get("platform")
                action = parsed.get("action") or "post"
                if not platform:
                    return {"url": url, "error": "Could not detect platform",
                            "status": "failed"}
                try:
                    scraper = registry.get_instance(
                        platform, self.client, self.settings)
                except Exception as exc:
                    raise LocalHTTPException(400, str(exc)) from exc
                data = await execute_social_action(
                    scraper, platform, url, action, None, 20)
                return {"url": url, "data": data, "platform": platform,
                        "status": "success"}
            except SocialActionError as exc:
                return {"url": url, "error": str(exc.detail), "status": "failed"}
            except LocalHTTPException as exc:
                return {"url": url, "error": str(exc.detail), "status": "failed"}
            except RateLimitError as exc:
                return {"url": url, "error": f"Rate limited by {exc.platform}",
                        "platform": exc.platform, "status": "failed"}
            except AuthRequiredError as exc:
                return {"url": url,
                        "error": f"Authentication required for {exc.platform}",
                        "platform": exc.platform, "status": "failed"}
            except NotFoundError as exc:
                return {"url": url, "error": f"Content not found on {exc.platform}",
                        "platform": exc.platform, "status": "failed"}
            except NotImplementedError as exc:
                return {"url": url, "error": str(exc), "status": "failed"}
            except Exception as exc:
                if isinstance(exc, (EngineBlockedError, HealBlockedError)):
                    return {"url": url,
                            "error": "Scraping blocked by platform (rate-limited or bot wall)",
                            "status": "failed"}
                if isinstance(exc, EngineError):
                    return {"url": url, "error": "Upstream request failed",
                            "status": "failed"}
                detail = (str(exc).strip().splitlines()[0][:200]
                          if str(exc).strip() else "Scraping failed")
                return {"url": url, "error": f"Scraping failed: {detail}",
                        "status": "failed"}

        if parallel:
            semaphore = asyncio.Semaphore(max_concurrent)

            async def limited_scrape(url: str) -> Dict[str, Any]:
                async with semaphore:
                    return await scrape_one(url)

            results = await asyncio.gather(*[limited_scrape(url) for url in urls])
        else:
            results = []
            for url in urls:
                results.append(await scrape_one(url))

        latency_ms = (time.perf_counter() - started) * 1000
        await self._record_usage(
            "/social/batch", status=200, latency_ms=latency_ms)
        return LocalResponse(200, {
            "count": len(results),
            "results": results,
            "latency_ms": round(latency_ms, 1),
        })

    # ---------------------------------------------------------------- graph
    @staticmethod
    def _graph_validation(payload: Dict[str, Any]) -> Optional[LocalResponse]:
        errors: list[Dict[str, Any]] = []
        query = payload.get("query")
        if not isinstance(query, str) or not (1 <= len(query) <= 500):
            errors.append(_validation_error(
                ["body", "query"],
                "String should have between 1 and 500 characters", input_=query))
        engine = payload.get("engine", "auto")
        if not isinstance(engine, str) or len(engine) > 32:
            errors.append(_validation_error(
                ["body", "engine"], "String should have at most 32 characters",
                "string_too_long", engine))
        num = payload.get("num", 5)
        if not isinstance(num, int) or isinstance(num, bool):
            errors.append(_validation_error(
                ["body", "num"], "Input should be a valid integer", "int_parsing", num))
        elif not (1 <= num <= 10):
            errors.append(_validation_error(
                ["body", "num"], "Input should be between 1 and 10",
                "value_error", num))
        max_tokens = payload.get("max_tokens")
        if max_tokens is not None:
            if not isinstance(max_tokens, int) or isinstance(max_tokens, bool):
                errors.append(_validation_error(
                    ["body", "max_tokens"], "Input should be a valid integer",
                    "int_parsing", max_tokens))
            elif not (64 <= max_tokens <= 32000):
                errors.append(_validation_error(
                    ["body", "max_tokens"], "Input should be between 64 and 32000",
                    "value_error", max_tokens))
        deadline_ms = payload.get("deadline_ms")
        if deadline_ms is not None:
            if not isinstance(deadline_ms, int) or isinstance(deadline_ms, bool):
                errors.append(_validation_error(
                    ["body", "deadline_ms"], "Input should be a valid integer",
                    "int_parsing", deadline_ms))
            elif not (100 <= deadline_ms <= 60000):
                errors.append(_validation_error(
                    ["body", "deadline_ms"], "Input should be between 100 and 60000",
                    "value_error", deadline_ms))
        max_nodes = payload.get("max_nodes", 12)
        if not isinstance(max_nodes, int) or isinstance(max_nodes, bool):
            errors.append(_validation_error(
                ["body", "max_nodes"], "Input should be a valid integer",
                "int_parsing", max_nodes))
        elif not (1 <= max_nodes <= 32):
            errors.append(_validation_error(
                ["body", "max_nodes"], "Input should be between 1 and 32",
                "value_error", max_nodes))
        fetch_top = payload.get("fetch_top")
        if fetch_top is not None:
            if not isinstance(fetch_top, int) or isinstance(fetch_top, bool):
                errors.append(_validation_error(
                    ["body", "fetch_top"], "Input should be a valid integer",
                    "int_parsing", fetch_top))
            elif not (0 <= fetch_top <= 10):
                errors.append(_validation_error(
                    ["body", "fetch_top"], "Input should be between 0 and 10",
                    "value_error", fetch_top))
        intent = payload.get("intent")
        if intent is not None and (not isinstance(intent, str) or len(intent) > 64):
            errors.append(_validation_error(
                ["body", "intent"], "String should have at most 64 characters",
                "string_too_long", intent))
        if errors:
            return _validation_response(errors)
        return None

    @staticmethod
    def _graph_plan_kwargs(payload: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "engine": payload.get("engine", "auto"),
            "num": payload.get("num", 5),
            "max_tokens": payload.get("max_tokens"),
            "deadline_ms": payload.get("deadline_ms"),
            "max_nodes": payload.get("max_nodes", 12),
            "fetch_top": payload.get("fetch_top"),
            "intent": payload.get("intent"),
        }

    async def graph_plan(self, payload: Dict[str, Any]) -> LocalResponse:
        from jiro.errors import JiroError

        invalid = self._graph_validation(payload)
        if invalid is not None:
            return invalid
        query = payload.get("query")
        try:
            result = self.graph_service.plan(
                query, **self._graph_plan_kwargs(payload))
        except ValueError as exc:
            return LocalResponse(422, {"detail": str(exc)})
        except JiroError as exc:
            return _error_response(exc)
        except Exception:
            return _internal_error()
        return LocalResponse(200, {
            "graph": result.graph.model_dump(mode="json", by_alias=True),
            "estimate": result.estimate.model_dump(),
            "rationale": result.rationale,
            "alternatives": [a.model_dump() for a in result.alternatives],
        })

    async def graph_search(self, payload: Dict[str, Any]) -> LocalResponse:
        from jiro.errors import JiroError
        from jiro.graph.executor import GraphContext

        started = time.perf_counter()
        invalid = self._graph_validation(payload)
        if invalid is not None:
            return invalid
        query = payload.get("query")
        try:
            service = self.graph_service
            plan = service.plan(query, **self._graph_plan_kwargs(payload))
            context = GraphContext(
                settings=service.settings,
                orchestrator=service.orchestrator,
                scraper=service.scraper,
                cache=service.cache,
                extra={
                    "query": query,
                    "policy": plan.graph.policy,
                    "max_tokens": plan.graph.budget.max_tokens,
                    "fetch_top": plan.graph.policy.get("fetch_top", 0),
                },
            )
            run = await service.executor.run(plan.graph, context)
        except ValueError as exc:
            return LocalResponse(422, {"detail": str(exc)})
        except JiroError as exc:
            return _error_response(exc)
        except Exception:
            return _internal_error()

        out = run.to_dict()
        if payload.get("include_plan"):
            out["plan"] = {
                "graph": plan.graph.model_dump(mode="json", by_alias=True),
                "estimate": plan.estimate.model_dump(),
                "rationale": plan.rationale,
            }
        engine = payload.get("engine", "auto")
        await self._record_usage(
            "graph_search", status=200,
            latency_ms=(time.perf_counter() - started) * 1000,
            engine=engine, query=query,
            tokens={"in": int((run.packet or {}).get("used_tokens") or 0), "out": 0})
        return LocalResponse(200, out)


@asynccontextmanager
async def open_runtime(config: Optional[str] = None, *,
                       quiet: bool = True):
    """Open the services a one-shot CLI command needs and close them cleanly."""
    from jiro.cache import CacheManager
    from jiro.config import Settings
    from jiro.db import Database
    from jiro.log import setup_logging

    settings = Settings.load(config)
    if quiet:
        quiet_settings(settings)
        try:
            setup_logging(
                level=settings.logging.get("level", "critical"),
                file=settings.logging.get("file", ""),
            )
        except Exception:
            pass

    db = Database(settings.db_path)
    await db.connect()
    try:
        cache = CacheManager(
            db if settings.cache_type == "sqlite" else None,
            memory=settings.cache_type == "memory",
            ttl=settings.cache_ttl,
        )
        runtime = CLIRuntime(settings, db=db, cache=cache)
        yield runtime
    finally:
        try:
            if 'runtime' in locals():
                await runtime.aclose()
        except Exception:
            pass
        try:
            await db.close()
        except Exception:
            pass
