"""OAuth 2.1 resource-server and authorization-server support for MCP.

Implements the 2026-07-28 requirements that matter for a self-hosted server:

* RFC 9728 protected resource metadata, advertised on 401 responses.
* RFC 8414 / OIDC authorization server metadata.
* Client ID Metadata Documents (CIMD), the preferred client registration.
* Dynamic Client Registration (DCR) as the deprecated fallback.
* EMA / ID-JAG exchange (``urn:ietf:params:oauth:grant-type:jwt-bearer``) when
  an OIDC provider is configured.

The authorization endpoint reuses Jiro's existing API-key/JWT identity: the
person (or CLI) authorizing the client proves who they are with the same
credential they already use for the API. Access tokens minted by the token
endpoint are the existing Jiro JWTs with an audience bound to ``/mcp``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional

from jiro.auth import AuthManager, hash_key
from jiro.db import Database
from jiro.log import get_logger

from . import extensions

log = get_logger("jiro.mcp.oauth")

EMA_EXTENSION = extensions.EMA
ID_JAG_PROFILE = "urn:ietf:params:oauth:grant-profile:id-jag"
JWT_BEARER_GRANT = "urn:ietf:params:oauth:grant-type:jwt-bearer"
AUTHORIZATION_CODE_GRANT = "authorization_code"

CIMD_MAX_BYTES = 64 * 1024
CIMD_TTL_SECONDS = 300.0
CODE_TTL_SECONDS = 300.0


class OAuthError(Exception):
    """An OAuth error response (RFC 6749 section 5.2)."""

    def __init__(self, error: str, description: str, *, status: int = 400) -> None:
        super().__init__(description)
        self.error = error
        self.description = description
        self.status = status


@dataclass(frozen=True)
class ClientMetadata:
    client_id: str
    client_name: str
    redirect_uris: List[str]
    token_endpoint_auth_method: str = "none"
    source: str = "dcr"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "client_id": self.client_id,
            "client_name": self.client_name,
            "redirect_uris": list(self.redirect_uris),
            "token_endpoint_auth_method": self.token_endpoint_auth_method,
            "grant_types": [AUTHORIZATION_CODE_GRANT],
            "response_types": ["code"],
        }


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def pkce_challenge(verifier: str) -> str:
    """S256 code challenge for a PKCE verifier."""
    return _b64url(hashlib.sha256(verifier.encode("ascii")).digest())


def _hash_code(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def is_cimd_client_id(client_id: str) -> bool:
    """True when ``client_id`` is an HTTPS URL with a path."""
    try:
        parsed = urllib.parse.urlparse(client_id)
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and bool(parsed.hostname)
        and parsed.path not in ("", "/")
        and not parsed.query
        and not parsed.fragment
    )


def validate_redirect_uri(uri: str) -> None:
    if not isinstance(uri, str) or not uri:
        raise OAuthError("invalid_redirect_uri", "redirect_uri must be a non-empty string")
    parsed = urllib.parse.urlparse(uri)
    if parsed.fragment:
        raise OAuthError("invalid_redirect_uri", "redirect_uri must not have a fragment")
    if parsed.scheme not in ("http", "https"):
        raise OAuthError("invalid_redirect_uri", "redirect_uri must use http or https")
    if not parsed.hostname:
        raise OAuthError("invalid_redirect_uri", "redirect_uri has no host")
    local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
    if parsed.scheme == "http" and not local:
        raise OAuthError(
            "invalid_redirect_uri",
            "http redirect_uri is only allowed for localhost",
        )


def validate_cimd_document(client_id: str, document: Mapping[str, Any]) -> ClientMetadata:
    """Validate a Client ID Metadata Document per the MCP 2026-07-28 rules."""
    if not isinstance(document, Mapping):
        raise OAuthError("invalid_client_metadata", "CIMD document must be a JSON object")
    if document.get("client_id") != client_id:
        raise OAuthError(
            "invalid_client_metadata",
            "CIMD client_id does not match the document URL",
        )
    name = document.get("client_name")
    if not isinstance(name, str) or not name.strip():
        raise OAuthError("invalid_client_metadata", "CIMD client_name is required")
    redirect_uris = document.get("redirect_uris")
    if not isinstance(redirect_uris, list) or not redirect_uris:
        raise OAuthError("invalid_client_metadata", "CIMD redirect_uris is required")
    for uri in redirect_uris:
        validate_redirect_uri(uri)
    method = document.get("token_endpoint_auth_method", "none")
    if method not in ("none", "private_key_jwt"):
        raise OAuthError(
            "invalid_client_metadata",
            "CIMD token_endpoint_auth_method must be none or private_key_jwt",
        )
    return ClientMetadata(
        client_id=client_id,
        client_name=name.strip(),
        redirect_uris=list(redirect_uris),
        token_endpoint_auth_method=method,
        source="cimd",
    )


class MCPOAuthService:
    """State shared by the OAuth discovery, authorize, token and register routes."""

    def __init__(
        self,
        settings: Any,
        db: Database,
        auth: AuthManager,
        *,
        cimd_fetcher: Optional[Callable[[str], Awaitable[Mapping[str, Any]]]] = None,
        id_jag_verifier: Optional[Callable[[str, str], Awaitable[Mapping[str, Any]]]] = None,
        id_jag_provisioner: Optional[Callable[[Mapping[str, Any]], Awaitable[Dict[str, Any]]]] = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.auth = auth
        self._cimd_fetcher = cimd_fetcher or self._fetch_cimd
        self._id_jag_verifier = id_jag_verifier
        self._id_jag_provisioner = id_jag_provisioner
        self._cimd_cache: Dict[str, tuple[float, ClientMetadata]] = {}
        self._ready = False
        self.ema_enabled = bool(settings.get("auth.oidc"))

    # ------------------------------------------------------------- metadata
    def protected_resource_metadata(self, base_url: str) -> Dict[str, Any]:
        return {
            "resource": f"{base_url}/mcp",
            "authorization_servers": [base_url],
            "bearer_methods_supported": ["header"],
            "scopes_supported": ["search", "scrape", "ai"],
            "resource_name": "Jiro MCP",
            "resource_documentation": "https://github.com/DevAnimecx/jiro",
        }

    def authorization_server_metadata(self, base_url: str) -> Dict[str, Any]:
        metadata: Dict[str, Any] = {
            "issuer": base_url,
            "authorization_endpoint": f"{base_url}/oauth/authorize",
            "token_endpoint": f"{base_url}/oauth/token",
            "registration_endpoint": f"{base_url}/oauth/register",
            "response_types_supported": ["code"],
            "grant_types_supported": [AUTHORIZATION_CODE_GRANT],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none", "private_key_jwt"],
            "scopes_supported": ["search", "scrape", "ai"],
            "client_id_metadata_document_supported": True,
            "authorization_response_iss_parameter_supported": True,
            "resource": f"{base_url}/mcp",
        }
        if self.ema_enabled:
            metadata["grant_types_supported"].append(JWT_BEARER_GRANT)
            metadata["authorization_grant_profiles_supported"] = [ID_JAG_PROFILE]
        return metadata

    # ---------------------------------------------------------------- store
    async def _ensure_tables(self) -> None:
        if self._ready:
            return
        await self.db.execute(
            "CREATE TABLE IF NOT EXISTS mcp_oauth_clients ("
            " client_id TEXT PRIMARY KEY,"
            " client_name TEXT NOT NULL,"
            " redirect_uris TEXT NOT NULL,"
            " token_endpoint_auth_method TEXT NOT NULL,"
            " source TEXT NOT NULL,"
            " created_at REAL NOT NULL)"
        )
        await self.db.execute(
            "CREATE TABLE IF NOT EXISTS mcp_oauth_codes ("
            " code_hash TEXT PRIMARY KEY,"
            " client_id TEXT NOT NULL,"
            " key_id TEXT NOT NULL,"
            " redirect_uri TEXT NOT NULL,"
            " scope TEXT,"
            " code_challenge TEXT NOT NULL,"
            " expires_at REAL NOT NULL,"
            " used INTEGER NOT NULL DEFAULT 0)"
        )
        self._ready = True

    async def register_client(self, payload: Mapping[str, Any],
                              *, source: str = "dcr") -> Dict[str, Any]:
        await self._ensure_tables()
        redirect_uris = payload.get("redirect_uris")
        if not isinstance(redirect_uris, list) or not redirect_uris:
            raise OAuthError("invalid_client_metadata", "redirect_uris is required")
        for uri in redirect_uris:
            validate_redirect_uri(uri)
        if payload.get("application_type") not in (None, "web", "native"):
            raise OAuthError("invalid_client_metadata", "unsupported application_type")
        method = payload.get("token_endpoint_auth_method", "none")
        if method != "none":
            raise OAuthError(
                "invalid_client_metadata",
                "only public clients (token_endpoint_auth_method=none) are supported",
            )
        client_id = "jrc_" + secrets.token_urlsafe(18)
        name = str(payload.get("client_name") or "MCP client")[:200]
        await self.db.execute(
            "INSERT INTO mcp_oauth_clients"
            " (client_id, client_name, redirect_uris, token_endpoint_auth_method, source, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (client_id, name, json.dumps(list(redirect_uris)), method, source, time.time()),
        )
        return {
            "client_id": client_id,
            "client_id_issued_at": int(time.time()),
            "client_name": name,
            "redirect_uris": list(redirect_uris),
            "grant_types": [AUTHORIZATION_CODE_GRANT],
            "response_types": ["code"],
            "token_endpoint_auth_method": method,
            "application_type": payload.get("application_type") or "web",
        }

    async def get_client(self, client_id: str) -> ClientMetadata:
        if not isinstance(client_id, str) or not client_id:
            raise OAuthError("invalid_client", "client_id is required")

        configured = self.settings.get("auth.oauth.clients", {}) or {}
        entry = configured.get(client_id) if isinstance(configured, Mapping) else None
        if isinstance(entry, Mapping):
            return validate_cimd_document(client_id, {
                "client_id": client_id,
                "client_name": entry.get("client_name", client_id),
                "redirect_uris": entry.get("redirect_uris", []),
                "token_endpoint_auth_method": entry.get(
                    "token_endpoint_auth_method", "none"),
            })

        if is_cimd_client_id(client_id):
            return await self._cimd(client_id)

        await self._ensure_tables()
        row = await self.db.fetchone(
            "SELECT * FROM mcp_oauth_clients WHERE client_id = ?", (client_id,))
        if row is None:
            raise OAuthError("invalid_client", "unknown client_id")
        return ClientMetadata(
            client_id=row["client_id"],
            client_name=row["client_name"],
            redirect_uris=json.loads(row["redirect_uris"]),
            token_endpoint_auth_method=row["token_endpoint_auth_method"],
            source=row["source"],
        )

    async def _cimd(self, client_id: str) -> ClientMetadata:
        cached = self._cimd_cache.get(client_id)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        try:
            document = await self._cimd_fetcher(client_id)
        except OAuthError:
            raise
        except Exception as exc:
            raise OAuthError("invalid_client", f"could not fetch CIMD: {exc}")
        metadata = validate_cimd_document(client_id, document)
        self._cimd_cache[client_id] = (
            time.monotonic() + CIMD_TTL_SECONDS, metadata)
        return metadata

    async def _fetch_cimd(self, client_id: str) -> Mapping[str, Any]:
        import httpx

        from jiro.security import async_validate_target_url

        parsed = urllib.parse.urlparse(client_id)
        if parsed.scheme != "https":
            raise OAuthError("invalid_client", "client_id must use https")
        try:
            await async_validate_target_url(client_id)
        except Exception as exc:
            raise OAuthError("invalid_client", f"client_id is not fetchable: {exc}")
        async with httpx.AsyncClient(follow_redirects=False, timeout=5.0) as client:
            response = await client.get(
                client_id, headers={"Accept": "application/json"})
        if response.status_code != 200:
            raise OAuthError(
                "invalid_client",
                f"CIMD fetch returned HTTP {response.status_code}",
            )
        if len(response.content) > CIMD_MAX_BYTES:
            raise OAuthError("invalid_client", "CIMD document is too large")
        try:
            return response.json()
        except ValueError:
            raise OAuthError("invalid_client", "CIMD document is not valid JSON")

    # -------------------------------------------------------------- authorize
    @staticmethod
    def _redirect_uri_allowed(client: ClientMetadata, redirect_uri: str) -> bool:
        return redirect_uri in client.redirect_uris

    async def create_authorization_code(
        self,
        *,
        client_id: str,
        redirect_uri: str,
        code_challenge: str,
        key_id: str,
        scope: str,
    ) -> str:
        await self._ensure_tables()
        code = secrets.token_urlsafe(32)
        await self.db.execute(
            "INSERT INTO mcp_oauth_codes"
            " (code_hash, client_id, key_id, redirect_uri, scope, code_challenge,"
            "  expires_at, used) VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
            (_hash_code(code), client_id, key_id, redirect_uri, scope,
             code_challenge, time.time() + CODE_TTL_SECONDS),
        )
        return code

    async def consume_authorization_code(
        self,
        *,
        code: str,
        client_id: str,
        redirect_uri: str,
        code_verifier: str,
    ) -> tuple[str, str]:
        await self._ensure_tables()
        row = await self.db.fetchone(
            "SELECT * FROM mcp_oauth_codes WHERE code_hash = ?", (_hash_code(code),))
        if row is None or row["used"]:
            raise OAuthError("invalid_grant", "authorization code is invalid")
        if row["expires_at"] < time.time():
            raise OAuthError("invalid_grant", "authorization code expired")
        if row["client_id"] != client_id:
            raise OAuthError("invalid_grant", "authorization code was issued to another client")
        if row["redirect_uri"] != redirect_uri:
            raise OAuthError("invalid_grant", "redirect_uri does not match the authorization request")
        if not isinstance(code_verifier, str) or not code_verifier:
            raise OAuthError("invalid_grant", "code_verifier is required")
        if not hmac.compare_digest(pkce_challenge(code_verifier), row["code_challenge"]):
            raise OAuthError("invalid_grant", "PKCE verification failed")
        await self.db.execute(
            "UPDATE mcp_oauth_codes SET used = 1 WHERE code_hash = ?",
            (_hash_code(code),),
        )
        return row["key_id"], row["scope"] or "search"

    # ------------------------------------------------------------------ EMA
    async def verify_id_jag(self, assertion: str, base_url: str,
                            client_id: str = "") -> Mapping[str, Any]:
        if self._id_jag_verifier is not None:
            return await self._id_jag_verifier(assertion, base_url)
        if not self.ema_enabled:
            raise OAuthError(
                "invalid_grant",
                "enterprise-managed authorization is not configured",
            )
        from authlib.jose import jwt as jose_jwt

        provider = self.settings.get("auth.ema.provider")
        configs = self.settings.get("auth.oidc", {}) or {}
        if not provider:
            provider = next(iter(configs), None)
        if not provider or provider not in configs:
            raise OAuthError("invalid_grant", "EMA provider is not configured")
        config = configs[provider]
        oidc = self.auth._oidc_authenticator
        if oidc is None:
            raise OAuthError("invalid_grant", "OIDC authenticator is not available")
        try:
            jwks = await oidc._get_jwks(oidc.get_config(provider))
            claims = jose_jwt.decode(assertion, jwks, claims_options={
                "iss": {"essential": True, "value": config.get("issuer", "")},
                "aud": {"essential": True, "value": base_url},
            })
            claims.validate()
        except Exception as exc:
            raise OAuthError("invalid_grant", f"ID-JAG validation failed: {exc}")
        assertion_client = claims.get("client_id")
        if client_id and assertion_client and assertion_client != client_id:
            raise OAuthError("invalid_grant", "ID-JAG was issued to another client")
        resource = claims.get("resource")
        if resource and resource != f"{base_url}/mcp":
            raise OAuthError("invalid_grant", "ID-JAG resource does not match this server")
        return dict(claims)

    async def provision_id_jag(self, claims: Mapping[str, Any]) -> Dict[str, Any]:
        if self._id_jag_provisioner is not None:
            return await self._id_jag_provisioner(claims)
        oidc = self.auth._oidc_authenticator
        if oidc is None:
            raise OAuthError("invalid_grant", "OIDC authenticator is not available")
        provider = self.settings.get("auth.ema.provider")
        configs = self.settings.get("auth.oidc", {}) or {}
        if not provider:
            provider = next(iter(configs), None)
        if not provider:
            raise OAuthError("invalid_grant", "EMA provider is not configured")
        user = await oidc.provision_user(dict(claims), provider)
        record = await self.db.key_get(user["id"])
        if record is not None:
            return record
        await self.db.key_create(
            user["id"],
            f"ema:{claims.get('email') or user['id']}",
            hash_key(secrets.token_urlsafe(32)),
            "ema",
            "user",
            ["search", "scrape", "ai"],
            0,
        )
        record = await self.db.key_get(user["id"])
        if record is None:
            raise OAuthError("invalid_grant", "could not provision an identity")
        return record


def auth_error_headers(base_url: str) -> Dict[str, str]:
    """WWW-Authenticate value pointing at the protected resource metadata."""
    metadata = f"{base_url}/.well-known/oauth-protected-resource/mcp"
    return {
        "WWW-Authenticate":
            f'Bearer resource_metadata="{metadata}", scope="search"',
    }
