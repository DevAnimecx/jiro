"""Authentication & authorization.

* API keys — full keys look like ``jsk_<32 hex>``; only SHA-256 digests are
  stored at rest (PRD §7.1). Lookup by 8-char prefix + full digest.
* JWT — optional bearer tokens minted from an admin/user API key.
* Rate limiting — sliding window per key / per IP (in-memory).
"""

from __future__ import annotations

import hashlib
import os
import secrets
import time
import uuid
from typing import Any, Dict, List, Optional

import jwt


from jiro.config import Settings
from jiro.errors import (
    AuthError,
    ConfigError,
    JiroPermissionError,
    RateLimitError,
)
from jiro.db import Database
from jiro.session import SessionManager

KEY_PREFIX = "jsk_"
KEY_ID_PREFIX = "key_"


def hash_key(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def generate_api_key() -> str:
    return KEY_PREFIX + secrets.token_hex(16)


def generate_key_id() -> str:
    return KEY_ID_PREFIX + uuid.uuid4().hex[:16]


def key_prefix_of(api_key: str) -> str:
    return api_key[: len(KEY_PREFIX) + 8]


class AuthManager:
    def __init__(self, settings: Settings, db: Database) -> None:
        self.settings = settings
        self.db = db
        self._windows: Dict[str, List[float]] = {}
        self._redis = None
        self._redis_url = (
            settings.get("cache.url", "redis://localhost:6379/0")
            if settings.cache_type == "redis" else None
        )
        self.jwt_algorithm = settings.get("auth.jwt_algorithm", "HS256") or "HS256"
        self._session_manager = SessionManager(settings, db)
        self._oidc_authenticator = None
        if settings.get("auth.oidc"):
            from jiro.auth_oidc import OIDCAuthenticator
            self._oidc_authenticator = OIDCAuthenticator(settings)

    # ------------------------------------------------------ startup validation
    def validate_security_config(self) -> None:
        """Refuse to start with an insecure auth/JWT configuration.

        Raises ``ConfigError`` when auth is enabled but the JWT secret is
        missing or too short (HS256), or when RS256 is selected without keys.
        """
        if not self.settings.auth_enabled:
            return
        if self.jwt_algorithm == "HS256":
            secret = self.settings.jwt_secret
            if not secret:
                raise ConfigError(
                    "auth.jwt_secret is empty but auth is enabled",
                    details={"hint": "set auth.jwt_secret to >=32 random bytes"},
                )
            if len(secret) < 32:
                raise ConfigError(
                    "auth.jwt_secret is shorter than 32 bytes",
                    details={"hint": "use e.g. `openssl rand -hex 32`"},
                )
        elif self.jwt_algorithm == "RS256":
            if not self.settings.get("auth.jwt_private_key"):
                raise ConfigError(
                    "auth.jwt_algorithm is RS256 but auth.jwt_private_key is missing")
        else:
            raise ConfigError(f"unsupported auth.jwt_algorithm: {self.jwt_algorithm}")

    # ------------------------------------------------------------------ keys
    async def create_key(self, name: str, role: str = "user",
                         scopes: Optional[List[str]] = None,
                         rate_limit_rpm: int = 0) -> Dict[str, Any]:
        role = role if role in ("admin", "user") else "user"
        api_key = generate_api_key()
        key_id = generate_key_id()
        await self.db.key_create(
            key_id=key_id,
            name=name,
            key_hash=hash_key(api_key),
            prefix=key_prefix_of(api_key),
            role=role,
            scopes=scopes or ["search", "scrape", "ai"],
            rate_limit_rpm=rate_limit_rpm,
        )
        return {"id": key_id, "api_key": api_key, "name": name, "role": role}

    async def ensure_bootstrap_admin(self) -> Optional[Dict[str, Any]]:
        """Seed an admin key from ``JIRO_ADMIN_KEY`` when no admin key exists.

        Enabling auth on a fresh install otherwise locks every admin endpoint
        behind a key that cannot exist yet. The seed only happens while the
        database has no active admin key, so the variable cannot stack up extra
        admins on every restart.
        """
        if not self.settings.auth_enabled:
            return None
        raw = os.environ.get("JIRO_ADMIN_KEY", "")
        if not raw:
            return None
        keys = await self.db.key_list(include_revoked=False)
        if any(key.get("role") == "admin" for key in keys):
            return None
        if len(raw) < 16:
            raise ConfigError(
                "JIRO_ADMIN_KEY is too short",
                details={"hint": "use at least 16 characters, e.g. `jsk_` + 32 hex"},
            )
        key_id = generate_key_id()
        await self.db.key_create(
            key_id=key_id,
            name="bootstrap",
            key_hash=hash_key(raw),
            prefix=key_prefix_of(raw),
            role="admin",
            scopes=["search", "scrape", "ai", "admin"],
            rate_limit_rpm=0,
        )
        return {"id": key_id, "name": "bootstrap", "role": "admin"}

    async def authenticate(self, api_key: str) -> Dict[str, Any]:
        """Resolve an API key to its record; raises AuthError if invalid."""
        key_hash = hash_key(api_key)
        record = await self.db.key_get_by_hash(key_hash)
        if record is None:
            raise AuthError("invalid API key", details={"hint": "check your key"})
        await self.db.key_touch(record["id"])
        return record

    async def authorize(self, record: Dict[str, Any], *, scope: str = "search") -> None:
        if record.get("revoked"):
            raise AuthError("API key revoked")
        if record.get("role") == "admin":
            return
        if scope == "admin":
            raise JiroPermissionError(
                "admin scope requires an admin role",
                details={"required": scope, "role": record.get("role")},
            )
        scopes: List[str] = record.get("scopes") or []
        if scope not in scopes:
            raise JiroPermissionError(
                f"API key lacks scope '{scope}'",
                details={"required": scope, "scopes": scopes},
            )

    def require_admin(self, record: Optional[Dict[str, Any]]) -> None:
        if record is None or record.get("role") != "admin":
            raise JiroPermissionError("admin role required")

    # ------------------------------------------------------------------- RBAC
    async def authorize_rbac(self, record: Dict[str, Any], permission: str) -> None:
        """Check RBAC permission for a record."""
        from jiro.rbac import get_rbac_manager
        rbac = get_rbac_manager(self.db, self.settings)
        identity = record.get("id", "")
        await rbac.require_permission(identity, permission)

    async def issue_token(self, api_key: str) -> Dict[str, Any]:
        record = await self.authenticate(api_key)
        return await self.issue_token_for_record(record)

    async def issue_token_for_record(self, record: Dict[str, Any], *,
                                     audience: Optional[str] = None) -> Dict[str, Any]:
        """Mint a JWT for an already-authenticated key record.

        ``audience`` binds the token to one resource (RFC 8707). MCP OAuth
        tokens set it to the ``/mcp`` endpoint so a token minted for the API
        cannot be replayed against another audience.
        """
        ttl = self.settings.jwt_ttl_minutes * 60
        now = int(time.time())
        jti = str(uuid.uuid4())
        payload = {
            "sub": record["id"],
            "role": record["role"],
            "iat": now,
            "exp": now + ttl,
            "jti": jti,
        }
        if audience:
            payload["aud"] = audience
            payload["resource"] = audience
        if self.jwt_algorithm == "RS256":
            key = self.settings.get("auth.jwt_private_key")
            if not key:
                raise AuthError("JWT RS256 private key not configured")
            payload["kid"] = self.settings.get("auth.jwt_key_id", "jiro-default")
            token = jwt.encode(payload, key, algorithm="RS256")
        else:
            secret = self.settings.jwt_secret
            if not secret:
                raise AuthError("JWT auth is not configured (set auth.jwt_secret)")
            token = jwt.encode(payload, secret, algorithm="HS256")
        
        await self._session_manager.create_session(
            key_id=record["id"],
            jti=jti,
            expires_at=now + ttl,
        )
        
        return {"access_token": token, "token_type": "bearer",
                "expires_in": ttl, "scope": record["role"]}

    def decode_token(self, token: str, *, audience: Optional[str] = None) -> Dict[str, Any]:
        if self.jwt_algorithm == "RS256":
            key = self.settings.get("auth.jwt_public_key")
            if not key:
                raise AuthError("JWT RS256 public key not configured")
            verify_key = key
        else:
            verify_key = self.settings.jwt_secret
            if not verify_key:
                raise AuthError("JWT auth is not configured (set auth.jwt_secret)")
        try:
            kwargs: Dict[str, Any] = {"algorithms": [self.jwt_algorithm]}
            if audience is not None:
                kwargs["audience"] = audience
            else:
                # Existing API tokens have no `aud`; OAuth tokens do and are
                # validated by the caller with an explicit audience.
                kwargs["options"] = {"verify_aud": False}
            claims = jwt.decode(token, verify_key, **kwargs)
            return claims
        except jwt.ExpiredSignatureError as exc:
            raise AuthError("token expired") from exc
        except jwt.InvalidTokenError as exc:
            raise AuthError("invalid token") from exc
    
    async def validate_token(self, token: str, *,
                             audience: Optional[str] = None) -> Dict[str, Any]:
        claims = self.decode_token(token, audience=audience)
        jti = claims.get("jti")
        if jti and not await self._session_manager.is_session_valid(jti):
            raise AuthError("token revoked (session invalid)")
        return claims

    async def revoke_token(self, token: str) -> None:
        try:
            claims = await self.validate_token(token)
            jti = claims.get("jti")
            if jti:
                await self._session_manager.revoke_session(jti)
        except AuthError:
            pass
    
    async def revoke_all_user_tokens(self, key_id: str) -> int:
        return await self._session_manager.revoke_all_sessions(key_id)
    
    async def authenticate_oidc(self, token: str, provider: str) -> Dict[str, Any]:
        if not self._oidc_authenticator:
            raise AuthError("OIDC not configured")
        
        claims = await self._oidc_authenticator.validate_token(token, provider)
        
        user = await self._oidc_authenticator.provision_user(claims, provider)
        
        return {
            "id": user["id"],
            "name": user.get("name", ""),
            "email": user.get("email", ""),
            "role": "user",
            "oidc_provider": provider,
            "oidc_subject": user.get("subject", ""),
        }

    def check_rate_limit(self, bucket: str, rpm: Optional[int] = None) -> None:
        limit = rpm if rpm is not None else self.settings.rate_limit_rpm
        if limit <= 0:
            return
        now = time.time()
        window = self._windows.setdefault(bucket, [])
        window[:] = [t for t in window if now - t < 60]
        if len(window) >= limit:
            raise RateLimitError(
                f"rate limit exceeded: {limit} requests per minute",
                details={"bucket": bucket, "limit": limit},
            )
        window.append(now)

    async def check_rate_limit_async(self, bucket: str,
                                     rpm: Optional[int] = None) -> None:
        limit = rpm if rpm is not None else self.settings.rate_limit_rpm
        if limit <= 0:
            return
        if self._redis_url:
            await self._redis_sliding_window(bucket, limit)
            return
        self.check_rate_limit(bucket, rpm)

    async def _redis_sliding_window(self, bucket: str, limit: int) -> None:
        client = await self._get_redis()
        if client is None:
            self.check_rate_limit(bucket, limit)
            return
        key = f"jiro:ratelimit:{bucket}"
        now = time.time()
        try:
            async with client.pipeline() as pipe:
                pipe.zremrangebyscore(key, 0, now - 60)
                pipe.zcard(key)
                pipe.zadd(key, {str(now): now})
                pipe.expire(key, 65)
                results = await pipe.execute()
            count = results[1]
            if count >= limit:
                raise RateLimitError(
                    f"rate limit exceeded: {limit} requests per minute",
                    details={"bucket": bucket, "limit": limit},
                )
        except RateLimitError:
            raise
        except Exception:
            self.check_rate_limit(bucket, limit)

    async def _get_redis(self):
        if self._redis is not None:
            return self._redis
        try:
            import redis.asyncio as aioredis
            self._redis = aioredis.from_url(self._redis_url, decode_responses=False)
            return self._redis
        except Exception:
            self._redis = None
            return None

    def reset_rate_limits(self) -> None:
        self._windows.clear()


def _extract_key(request: Any) -> Optional[str]:
    """Extract API key from request. SECURITY: Header-only authentication.
    
    Accepts:
    - X-API-Key header (preferred)
    - Authorization: Bearer <key> header (alternative)
    
    SECURITY: Query parameter authentication is disabled to prevent
    credential leakage in logs, browser history, and Referer headers.
    """
    # Primary: X-API-Key header
    header = request.headers.get("X-API-Key")
    if header:
        return header
    
    # Secondary: Authorization: Bearer header (for API key as bearer token)
    authz = request.headers.get("Authorization", "")
    if authz.lower().startswith("bearer "):
        token = authz[7:].strip()
        # Only treat as API key if it doesn't look like a JWT (JWT has 3 parts separated by dots)
        if token.count(".") != 2:
            return token
    
    return None


class AuthContext:
    """Carries the resolved identity through a request."""

    def __init__(self, record: Optional[Dict[str, Any]] = None, *,
                 via_jwt: bool = False, bucket: str = "") -> None:
        self.record = record
        self.via_jwt = via_jwt
        self.bucket = bucket

    @property
    def key_id(self) -> Optional[str]:
        return self.record.get("id") if self.record else None

    @property
    def role(self) -> str:
        return (self.record or {}).get("role", "anonymous")

    @property
    def is_authenticated(self) -> bool:
        return self.record is not None


async def build_auth_context(request: Any, auth: AuthManager,
                             require: bool = True) -> AuthContext:
    """Resolve identity from API key header/param, Bearer JWT, or OIDC token."""
    api_key = _extract_key(request)
    if api_key:
        record = await auth.authenticate(api_key)
        return AuthContext(record, bucket=f"key:{record['id']}")

    authz = request.headers.get("Authorization", "")
    if authz.lower().startswith("bearer "):
        token = authz[7:].strip()
        
        # Try JWT first (has 3 dot-separated parts)
        if token.count(".") == 2:
            try:
                claims = await auth.validate_token(token)
                audience = claims.get("aud")
                if isinstance(audience, str):
                    configured = (
                        auth.settings.get("server.public_url", "")
                        or auth.settings.get("server.base_url", "")
                    )
                    base = str(configured).rstrip("/") if configured else str(request.base_url).rstrip("/")
                    request_url = base + request.url.path
                    if audience.rstrip("/") != request_url.rstrip("/"):
                        raise AuthError("token audience does not match this endpoint")
                jwt_record = await auth.db.key_get(claims.get("sub", ""))
                if jwt_record is None or jwt_record.get("revoked"):
                    raise AuthError("token subject revoked")
                return AuthContext(jwt_record, via_jwt=True, bucket=f"key:{jwt_record['id']}")
            except AuthError:
                raise
            except Exception:
                pass
        
        # Try OIDC token (opaque token or JWT with different format)
        oidc_provider = request.headers.get("X-OIDC-Provider")
        if oidc_provider:
            try:
                record = await auth.authenticate_oidc(token, oidc_provider)
                return AuthContext(record, bucket=f"oidc:{record['id']}")
            except AuthError:
                raise
            except Exception as exc:
                raise AuthError(f"OIDC authentication failed: {exc}")

    if require:
        raise AuthError("missing credentials: send X-API-Key or Authorization: Bearer")
    return AuthContext(bucket=f"ip:{request.client.host if request.client else 'unknown'}")



