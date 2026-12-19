"""Shared FastAPI dependencies."""

from __future__ import annotations

from typing import Any, Dict

from fastapi import Depends, Request

from jiro.auth import AuthContext, AuthManager, build_auth_context
from jiro.errors import AuthError, JiroPermissionError
from jiro.audit import ComplianceLogger
from jiro.cache import CacheManager
from jiro.config import Settings
from jiro.db import Database
from jiro.errors import ForbiddenError
from jiro.scraping.client import ScrapingClient
from jiro.scraping.engines import SearchOrchestrator


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_cache(request: Request) -> CacheManager:
    return request.app.state.cache


def get_client(request: Request) -> ScrapingClient:
    return request.app.state.scraper_client


def get_orchestrator(request: Request) -> SearchOrchestrator:
    return request.app.state.orchestrator


def get_auth_manager(request: Request) -> AuthManager:
    return request.app.state.auth


def get_llm(request: Request) -> Any:
    """Return the configured LLM instance.

    There is exactly one LLM configuration: the operator's. Headers cannot
    substitute a provider, model, or key.
    """
    return request.app.state.llm


def get_agent(request: Request) -> Any:
    return request.app.state.agent


def get_audit_logger_dep(request: Request) -> ComplianceLogger:
    return request.app.state.audit_logger


async def get_auth_context(
    request: Request,
    auth = Depends(get_auth_manager),
) -> AuthContext:
    settings: Settings = request.app.state.settings
    if not settings.auth_enabled:
        return AuthContext(bucket=f"ip:{request.client.host if request.client else 'anon'}")
    ctx = await build_auth_context(request, auth, require=True)
    # rate limit after identity resolution (per-process sliding window)
    await auth.check_rate_limit_async(ctx.bucket)
    return ctx


async def optional_auth_context(
    request: Request,
    auth = Depends(get_auth_manager),
) -> AuthContext:
    settings: Settings = request.app.state.settings
    if not settings.auth_enabled:
        return AuthContext(bucket=f"ip:{request.client.host if request.client else 'anon'}")
    return await build_auth_context(request, auth, require=False)


def require_scope(scope: str = "search"):
    async def _dep(
        request: Request,
        ctx: AuthContext = Depends(get_auth_context),
        auth = Depends(get_auth_manager),
    ) -> AuthContext:
        if ctx.record is not None:
            await auth.authorize(ctx.record, scope=scope)
        elif scope != "search":  # anonymous only gets search
            settings: Settings = request.app.state.settings
            # With auth disabled there is no key to authenticate against. Local
            # admin commands (jiro keys / jiro usage run the in-process app with
            # auth disabled) still require a key at the CLI layer; treat that
            # trusted local caller as an admin instead of rejecting it.
            if not settings.auth_enabled and scope == "admin":
                ctx.record = {
                    "id": None,
                    "name": "local-cli",
                    "role": "admin",
                    "scopes": ["search", "scrape", "ai", "admin"],
                    "revoked": False,
                }
            else:
                raise ForbiddenError(f"scope '{scope}' requires authentication")
        return ctx

    return _dep


async def record_usage(request: Request, *, endpoint: str, status: int = 200,
                       latency_ms: float = 0.0, engine: str | None = None,
                       query: str | None = None, cached: bool = False,
                       tokens: Dict[str, int] | None = None) -> None:
    """Best-effort usage accounting (never raises into the request path)."""
    try:
        settings: Settings = request.app.state.settings
        ctx: AuthContext = getattr(request.state, "auth", None) or AuthContext()
        db: Database = request.app.state.db
        q = query if settings.log_queries() else None
        await db.usage_add(
            key_id=ctx.key_id, endpoint=endpoint, engine=engine, query=q,
            status=status, latency_ms=latency_ms, cached=cached,
            tokens_in=(tokens or {}).get("in", 0),
            tokens_out=(tokens or {}).get("out", 0),
        )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Endpoint auth
# ---------------------------------------------------------------------------

def require_feature(feature: str):
    """Resolve the caller's identity for an endpoint.

    Every feature is available to every caller. This factory is kept so the
    routers stay readable (``Depends(require_feature("basic_search"))``) and
    so adding a real authorization rule later has one place to live.

    The ``feature`` argument is intentionally unused: there are no tiers.
    """
    async def _dep(
        ctx: AuthContext = Depends(get_auth_context),
    ) -> AuthContext:
        return ctx

    return _dep


def require_admin_dep(
    ctx: AuthContext = Depends(get_auth_context),
) -> AuthContext:
    """FastAPI dependency that requires admin role."""
    if ctx.record is None or ctx.record.get("role") != "admin":
        raise JiroPermissionError("admin role required")
    return ctx


def require_permission(permission: str):
    """FastAPI dependency factory that requires a specific RBAC permission.
    
    Usage::
        @router.delete("/users/{user_id}")
        async def delete_user(
            user_id: str,
            ctx: AuthContext = Depends(require_permission("users:delete")),
        ):
            ...
    """
    async def _dep(
        ctx: AuthContext = Depends(get_auth_context),
    ) -> AuthContext:
        if ctx.record is None:
            raise AuthError("authentication required")
        
        from jiro.rbac import get_rbac_manager
        from jiro.db import Database
        from jiro.config import Settings
        
        db = Database(Settings.load().db_path)
        rbac = get_rbac_manager(db, Settings.load())
        identity = ctx.key_id or ""
        
        if not await rbac.has_permission(identity, permission):
            raise JiroPermissionError(
                f"permission denied: {permission}",
                details={"required": permission, "identity": identity},
            )
        return ctx
    
    return _dep

