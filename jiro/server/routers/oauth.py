"""OAuth 2.1 discovery, registration, authorization and token endpoints.

These routes make Jiro a usable MCP authorization server without adding a
second identity system: the authorize step authenticates with the same API key
or JWT the REST API accepts.
"""

from __future__ import annotations

import html
import urllib.parse
from typing import Any, Dict, Optional

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from jiro.auth import build_auth_context
from jiro.errors import AuthError
from jiro.mcp.oauth import (
    MCPOAuthService,
    OAuthError,
    auth_error_headers,
)

router = APIRouter(tags=["oauth"])

_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _base_url(request: Request) -> str:
    settings = request.app.state.settings
    configured = settings.get("server.public_url", "") or settings.get("server.base_url", "")
    if configured:
        return str(configured).rstrip("/")
    return str(request.base_url).rstrip("/")


def _service(request: Request) -> MCPOAuthService:
    service: Optional[MCPOAuthService] = getattr(request.app.state, "mcp_oauth", None)
    if service is None:
        service = MCPOAuthService(
            request.app.state.settings,
            request.app.state.db,
            request.app.state.auth,
        )
        request.app.state.mcp_oauth = service
    return service


def _error(exc: OAuthError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status,
        content={"error": exc.error, "error_description": exc.description},
        headers=_NO_STORE,
    )


# --------------------------------------------------------------- discovery

@router.get("/.well-known/oauth-protected-resource",
            summary="OAuth protected resource metadata")
@router.get("/.well-known/oauth-protected-resource/mcp",
            include_in_schema=False)
async def protected_resource_metadata(request: Request) -> Dict[str, Any]:
    return _service(request).protected_resource_metadata(_base_url(request))


@router.get("/.well-known/oauth-authorization-server",
            summary="OAuth authorization server metadata")
@router.get("/.well-known/oauth-authorization-server/mcp",
            include_in_schema=False)
@router.get("/.well-known/openid-configuration", include_in_schema=False)
@router.get("/.well-known/openid-configuration/mcp", include_in_schema=False)
async def authorization_server_metadata(request: Request) -> Dict[str, Any]:
    return _service(request).authorization_server_metadata(_base_url(request))


# ------------------------------------------------------------ registration

@router.post("/oauth/register", summary="Dynamic client registration (deprecated)")
async def register_client(request: Request):
    try:
        payload = await request.json()
    except ValueError:
        return _error(OAuthError("invalid_client_metadata", "body must be JSON"))
    if not isinstance(payload, dict):
        return _error(OAuthError("invalid_client_metadata", "body must be a JSON object"))
    try:
        document = await _service(request).register_client(payload)
    except OAuthError as exc:
        return _error(exc)
    return JSONResponse(status_code=201, content=document)


# ------------------------------------------------------------- authorization

_AUTHORIZE_FIELDS = (
    "response_type", "client_id", "redirect_uri", "code_challenge",
    "code_challenge_method", "scope", "state", "resource",
)


async def _validated_authorize(service, params):
    """Validate an authorization request; returns (client, redirect_uri, challenge)."""
    if params.get("response_type") != "code":
        raise OAuthError("unsupported_response_type", "response_type must be code")
    if params.get("code_challenge_method") != "S256":
        raise OAuthError("invalid_request", "PKCE with S256 is required")
    challenge = params.get("code_challenge", "")
    if not challenge:
        raise OAuthError("invalid_request", "code_challenge is required")
    redirect_uri = params.get("redirect_uri", "")
    client = await service.get_client(params.get("client_id", ""))
    return client, redirect_uri, challenge


async def _finish_authorize(request, service, client, redirect_uri, challenge,
                            scope, state, record):
    allowed = set(record.get("scopes") or ["search"])
    if record.get("role") != "admin" and not set(scope.split()).issubset(allowed):
        return _error(OAuthError("invalid_scope", "requested scope exceeds the credential"))
    code = await service.create_authorization_code(
        client_id=client.client_id,
        redirect_uri=redirect_uri,
        code_challenge=challenge,
        key_id=record["id"],
        scope=scope,
    )
    query = {"code": code, "iss": _base_url(request)}
    if state:
        query["state"] = state
    separator = "&" if urllib.parse.urlparse(redirect_uri).query else "?"
    return RedirectResponse(
        url=f"{redirect_uri}{separator}{urllib.parse.urlencode(query)}",
        status_code=302,
        headers=_NO_STORE,
    )


def _consent_page(params, *, error: str = "", status: int = 200):
    """Minimal API-key login form for browser-driven clients."""
    hidden = "\n".join(
        f'<input type="hidden" name="{name}" value="{html.escape(params.get(name, ""))}">'
        for name in _AUTHORIZE_FIELDS
    )
    message = f'<p class="error">{html.escape(error)}</p>' if error else ""
    body = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Authorize MCP client</title>
<style>
 body{{font-family:system-ui,sans-serif;max-width:32rem;margin:4rem auto;padding:0 1rem;color:#111}}
 form{{display:grid;gap:.75rem;margin-top:1.5rem}}
 input[type=password]{{padding:.6rem;font:inherit;border:1px solid #bbb;border-radius:6px}}
 button{{padding:.6rem;font:inherit;border:0;border-radius:6px;background:#111;color:#fff;cursor:pointer}}
 .error{{color:#b00020}} code{{background:#f2f2f2;padding:.1rem .3rem;border-radius:4px}}
</style></head><body>
<h1>Authorize this MCP client</h1>
<p><strong>{html.escape(params.get("client_id", ""))}</strong> wants to use
the <code>{html.escape(params.get("scope", "search") or "search")}</code> scope
on this Jiro instance.</p>
{message}
<form method="post" action="/oauth/authorize">
{hidden}
<label for="api_key">API key</label>
<input id="api_key" name="api_key" type="password" autocomplete="off" required autofocus
       placeholder="jiro_...">
<button type="submit">Authorize</button>
</form>
<p><small>Create a key with <code>jiro keys create</code>. The key is exchanged
for a short-lived token and is not stored by the client.</small></p>
</body></html>"""
    return HTMLResponse(body, status_code=status, headers=_NO_STORE)


@router.get("/oauth/authorize", summary="OAuth authorization endpoint")
async def authorize(request: Request):
    params = request.query_params
    service = _service(request)
    try:
        client, redirect_uri, challenge = await _validated_authorize(service, params)
    except OAuthError as exc:
        return _error(exc)
    if not service._redirect_uri_allowed(client, redirect_uri):
        return _error(OAuthError("invalid_request", "redirect_uri is not registered for this client"))
    resource = params.get("resource") or f"{_base_url(request)}/mcp"
    if resource != f"{_base_url(request)}/mcp":
        return _error(OAuthError("invalid_target", "resource must be this MCP endpoint"))

    if request.headers.get("X-API-Key") or request.headers.get("Authorization"):
        try:
            ctx = await build_auth_context(request, request.app.state.auth, require=True)
        except AuthError as exc:
            return JSONResponse(
                status_code=401,
                content={"error": "access_denied", "error_description": exc.message},
                headers={**_NO_STORE, **auth_error_headers(_base_url(request))},
            )
        return await _finish_authorize(
            request, service, client, redirect_uri, challenge,
            params.get("scope") or "search", params.get("state", ""), ctx.record or {})

    return _consent_page(params)


@router.post("/oauth/authorize", include_in_schema=False)
async def authorize_submit(request: Request):
    form = await request.form()
    service = _service(request)
    params = {name: str(form.get(name, "")) for name in _AUTHORIZE_FIELDS}
    try:
        client, redirect_uri, challenge = await _validated_authorize(service, params)
    except OAuthError as exc:
        return _error(exc)
    if not service._redirect_uri_allowed(client, redirect_uri):
        return _error(OAuthError("invalid_request", "redirect_uri is not registered for this client"))
    resource = params.get("resource") or f"{_base_url(request)}/mcp"
    if resource != f"{_base_url(request)}/mcp":
        return _error(OAuthError("invalid_target", "resource must be this MCP endpoint"))
    try:
        record = await request.app.state.auth.authenticate(str(form.get("api_key", "")))
    except AuthError as exc:
        return _consent_page(params, error=exc.message, status=401)
    return await _finish_authorize(
        request, service, client, redirect_uri, challenge,
        params.get("scope") or "search", params.get("state", ""), record)


# -------------------------------------------------------------------- token

@router.post("/oauth/token", summary="OAuth token endpoint")
async def token(request: Request):
    form = await request.form()
    grant_type = form.get("grant_type")
    client_id = form.get("client_id", "")
    service = _service(request)
    base_url = _base_url(request)

    if not client_id:
        return _error(OAuthError("invalid_client", "client_id is required"))
    try:
        await service.get_client(client_id)
    except OAuthError as exc:
        return _error(exc)

    if grant_type == "authorization_code":
        try:
            key_id, scope = await service.consume_authorization_code(
                code=str(form.get("code", "")),
                client_id=client_id,
                redirect_uri=str(form.get("redirect_uri", "")),
                code_verifier=str(form.get("code_verifier", "")),
            )
        except OAuthError as exc:
            return _error(exc)
        record = await request.app.state.db.key_get(key_id)
        if record is None or record.get("revoked"):
            return _error(OAuthError("invalid_grant", "credential behind this code is no longer valid"))
        issued = await request.app.state.auth.issue_token_for_record(
            record, audience=f"{base_url}/mcp")
        return JSONResponse(
            status_code=200,
            content={**issued, "scope": scope},
            headers=_NO_STORE,
        )

    if grant_type == "urn:ietf:params:oauth:grant-type:jwt-bearer":
        assertion = form.get("assertion")
        if not assertion:
            return _error(OAuthError("invalid_request", "assertion is required"))
        try:
            claims = await service.verify_id_jag(
                str(assertion), base_url, client_id=client_id)
            record = await service.provision_id_jag(claims)
        except OAuthError as exc:
            return _error(exc)
        issued = await request.app.state.auth.issue_token_for_record(
            record, audience=f"{base_url}/mcp")
        return JSONResponse(
            status_code=200,
            content={**issued, "scope": "search"},
            headers=_NO_STORE,
        )

    return _error(OAuthError("unsupported_grant_type", f"unsupported grant_type: {grant_type}"))
