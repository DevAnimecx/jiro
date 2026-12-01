"""Tests for MCP OAuth: discovery, CIMD, DCR fallback and token exchange."""

from __future__ import annotations

import secrets
from urllib.parse import parse_qs, urlparse

import pytest

from jiro.mcp.oauth import (
    EMA_EXTENSION,
    ID_JAG_PROFILE,
    MCPOAuthService,
    OAuthError,
    pkce_challenge,
    validate_cimd_document,
)

BASE = "http://testserver"
REDIRECT = "http://localhost:8080/callback"


@pytest.fixture
def auth_settings(settings):
    settings.raw.setdefault("auth", {})
    settings.raw["auth"]["enabled"] = False
    settings.raw["auth"]["jwt_algorithm"] = "HS256"
    settings.raw["auth"]["jwt_secret"] = "x" * 40
    settings.raw.setdefault("server", {})["public_url"] = BASE
    return settings


@pytest.fixture
def http_client(auth_settings, monkeypatch):
    from starlette.testclient import TestClient

    from jiro.server import create_app

    monkeypatch.setenv("JIRO_MCP_SSE_MAX_LIFETIME", "3")
    auth_settings.raw["server"]["host"] = "127.0.0.1"
    auth_settings.raw["server"]["port"] = 18000
    auth_settings.raw["scraping"]["robots_txt"] = {"enabled": False}
    app = create_app(auth_settings)
    with TestClient(app) as client:
        yield client


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    return verifier, pkce_challenge(verifier)


def _register(client_id_client) -> str:
    response = client_id_client.post("/oauth/register", json={
        "client_name": "Test MCP client",
        "redirect_uris": [REDIRECT],
        "application_type": "native",
    })
    assert response.status_code == 201, response.text
    return response.json()["client_id"]


def _authorize(client_id_client, api_key: str, client_id: str,
               challenge: str, *, redirect_uri: str = REDIRECT):
    return client_id_client.get("/oauth/authorize", params={
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": "search",
        "state": "state-1",
    }, headers={"X-API-Key": api_key}, follow_redirects=False)


# --------------------------------------------------------------- discovery

def test_protected_resource_metadata(http_client):
    body = http_client.get("/.well-known/oauth-protected-resource").json()
    assert body["resource"] == f"{BASE}/mcp"
    assert body["authorization_servers"] == [BASE]
    assert "header" in body["bearer_methods_supported"]


def test_authorization_server_metadata(http_client):
    body = http_client.get("/.well-known/oauth-authorization-server").json()
    assert body["issuer"] == BASE
    assert body["authorization_endpoint"] == f"{BASE}/oauth/authorize"
    assert body["token_endpoint"] == f"{BASE}/oauth/token"
    assert body["registration_endpoint"] == f"{BASE}/oauth/register"
    assert body["client_id_metadata_document_supported"] is True
    assert body["authorization_response_iss_parameter_supported"] is True
    assert body["code_challenge_methods_supported"] == ["S256"]
    assert ID_JAG_PROFILE not in body.get("authorization_grant_profiles_supported", [])


def test_openid_configuration_mirrors_authorization_metadata(http_client):
    oidc = http_client.get("/.well-known/openid-configuration").json()
    assert oidc["issuer"] == BASE
    assert oidc["authorization_endpoint"] == f"{BASE}/oauth/authorize"


def test_ema_metadata_appears_when_oidc_is_configured(http_client, monkeypatch):
    settings = http_client.app.state.settings
    monkeypatch.setitem(settings.raw["auth"], "oidc", {
        "corp": {"provider": "generic", "issuer": "https://idp.example",
                 "client_id": "c", "client_secret": "s"},
    })
    fresh = MCPOAuthService(
        settings, http_client.app.state.db, http_client.app.state.auth)
    metadata = fresh.authorization_server_metadata(BASE)
    assert metadata["authorization_grant_profiles_supported"] == [ID_JAG_PROFILE]
    assert "urn:ietf:params:oauth:grant-type:jwt-bearer" in metadata["grant_types_supported"]
    assert fresh.ema_enabled


def test_401_advertises_resource_metadata(settings):
    from starlette.testclient import TestClient

    from jiro.server import create_app

    settings.raw.setdefault("auth", {})
    settings.raw["auth"]["enabled"] = True
    settings.raw["auth"]["jwt_algorithm"] = "HS256"
    settings.raw["auth"]["jwt_secret"] = "x" * 40
    settings.raw.setdefault("server", {})["public_url"] = BASE
    settings.raw["server"]["host"] = "127.0.0.1"
    settings.raw["server"]["port"] = 18000
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.post("/mcp", json={
            "jsonrpc": "2.0", "id": 1, "method": "ping",
            "params": {"_meta": {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28"}},
        }, headers={"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "ping"})
    assert response.status_code == 401
    assert "resource_metadata=" in response.headers["WWW-Authenticate"]


# -------------------------------------------------------------------- DCR

def test_dcr_registers_public_client(http_client):
    client_id = _register(http_client)
    assert client_id.startswith("jrc_")


def test_dcr_rejects_non_local_http_redirect(http_client):
    response = http_client.post("/oauth/register", json={
        "client_name": "Bad",
        "redirect_uris": ["http://evil.example/callback"],
    })
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_redirect_uri"


# ------------------------------------------------------------------- CIMD

def test_cimd_document_validation_rejects_mismatch():
    with pytest.raises(OAuthError):
        validate_cimd_document("https://client.example/oauth.json", {
            "client_id": "https://other.example/oauth.json",
            "client_name": "Client",
            "redirect_uris": [REDIRECT],
        })


def test_cimd_authorize_uses_fetched_document(http_client):
    from jiro.mcp.oauth import MCPOAuthService

    client_id = "https://client.example.com/oauth/client.json"

    async def fetcher(url: str):
        assert url == client_id
        return {
            "client_id": client_id,
            "client_name": "Example MCP client",
            "redirect_uris": [REDIRECT],
            "token_endpoint_auth_method": "none",
        }

    app = http_client.app
    app.state.mcp_oauth = MCPOAuthService(
        app.state.settings, app.state.db, app.state.auth, cimd_fetcher=fetcher)
    api_key = http_client.portal.call(
        app.state.auth.create_key, "cimd-test")["api_key"]
    verifier, challenge = _pkce()
    response = _authorize(http_client, api_key, client_id, challenge)
    assert response.status_code == 302, response.text
    assert "code=" in response.headers["location"]


def test_non_https_url_client_id_is_not_cimd(http_client):
    from jiro.mcp.oauth import MCPOAuthService

    app = http_client.app
    app.state.mcp_oauth = MCPOAuthService(
        app.state.settings, app.state.db, app.state.auth)
    response = http_client.get("/oauth/authorize", params={
        "response_type": "code",
        "client_id": "http://client.example/oauth.json",
        "redirect_uri": REDIRECT,
        "code_challenge": "x",
        "code_challenge_method": "S256",
    })
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_client"


# ------------------------------------------------------------- code + token

def test_authorization_code_flow_issues_usable_token(http_client):
    app = http_client.app
    key = http_client.portal.call(app.state.auth.create_key, "oauth-flow")
    client_id = _register(http_client)
    verifier, challenge = _pkce()

    authorized = _authorize(http_client, key["api_key"], client_id, challenge)
    assert authorized.status_code == 302
    params = parse_qs(urlparse(authorized.headers["location"]).query)
    assert params["iss"] == [BASE]
    code = params["code"][0]

    token_response = http_client.post("/oauth/token", data={
        "grant_type": "authorization_code",
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "code": code,
        "code_verifier": verifier,
    })
    assert token_response.status_code == 200, token_response.text
    access_token = token_response.json()["access_token"]

    ping = http_client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 1, "method": "ping",
        "params": {"_meta": {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28"}},
    }, headers={
        "MCP-Protocol-Version": "2026-07-28",
        "Mcp-Method": "ping",
        "Authorization": f"Bearer {access_token}",
    })
    assert ping.status_code == 200
    assert ping.json()["result"]["resultType"] == "complete"


def test_authorization_code_is_single_use(http_client):
    app = http_client.app
    key = http_client.portal.call(app.state.auth.create_key, "oauth-replay")
    client_id = _register(http_client)
    verifier, challenge = _pkce()
    authorized = _authorize(http_client, key["api_key"], client_id, challenge)
    code = parse_qs(urlparse(authorized.headers["location"]).query)["code"][0]

    form = {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "code": code,
        "code_verifier": verifier,
    }
    assert http_client.post("/oauth/token", data=form).status_code == 200
    replay = http_client.post("/oauth/token", data=form)
    assert replay.status_code == 400
    assert replay.json()["error"] == "invalid_grant"


def test_wrong_pkce_verifier_is_rejected(http_client):
    app = http_client.app
    key = http_client.portal.call(app.state.auth.create_key, "oauth-pkce")
    client_id = _register(http_client)
    _, challenge = _pkce()
    authorized = _authorize(http_client, key["api_key"], client_id, challenge)
    code = parse_qs(urlparse(authorized.headers["location"]).query)["code"][0]

    response = http_client.post("/oauth/token", data={
        "grant_type": "authorization_code",
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "code": code,
        "code_verifier": "wrong-verifier",
    })
    assert response.status_code == 400
    assert response.json()["error_description"] == "PKCE verification failed"


def test_authorize_requires_pkce(http_client):
    app = http_client.app
    key = http_client.portal.call(app.state.auth.create_key, "oauth-no-pkce")
    client_id = _register(http_client)
    response = http_client.get("/oauth/authorize", params={
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT,
    }, headers={"X-API-Key": key["api_key"]}, follow_redirects=False)
    assert response.status_code == 400
    assert "PKCE" in response.json()["error_description"]


# ------------------------------------------------------- browser consent form

def _authorize_params(client_id: str, challenge: str) -> dict:
    return {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": "search",
        "state": "state-1",
    }


def test_authorize_renders_consent_form_without_credentials(http_client):
    client_id = _register(http_client)
    _, challenge = _pkce()
    response = http_client.get(
        "/oauth/authorize", params=_authorize_params(client_id, challenge),
        follow_redirects=False)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert client_id in response.text
    assert 'name="api_key"' in response.text
    assert response.headers["cache-control"] == "no-store"


def test_consent_form_post_completes_code_flow(http_client):
    app = http_client.app
    key = http_client.portal.call(app.state.auth.create_key, "oauth-form")
    client_id = _register(http_client)
    verifier, challenge = _pkce()

    response = http_client.post("/oauth/authorize", data={
        **_authorize_params(client_id, challenge),
        "api_key": key["api_key"],
    }, follow_redirects=False)
    assert response.status_code == 302, response.text
    params = parse_qs(urlparse(response.headers["location"]).query)
    code = params["code"][0]
    assert params["state"] == ["state-1"]

    token_response = http_client.post("/oauth/token", data={
        "grant_type": "authorization_code",
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "code": code,
        "code_verifier": verifier,
    })
    assert token_response.status_code == 200, token_response.text
    assert token_response.json()["access_token"]


def test_consent_form_rejects_bad_api_key(http_client):
    client_id = _register(http_client)
    _, challenge = _pkce()
    response = http_client.post("/oauth/authorize", data={
        **_authorize_params(client_id, challenge),
        "api_key": "not-a-key",
    }, follow_redirects=False)
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("text/html")
    assert "invalid" in response.text.lower()


# -------------------------------------------------------------------- EMA

def test_ema_token_grant_uses_injected_verifier(http_client):
    from jiro.mcp.oauth import MCPOAuthService

    app = http_client.app
    client_id = _register(http_client)

    async def verifier(assertion: str, base_url: str):
        assert assertion == "id-jag"
        assert base_url == BASE
        return {"sub": "corp-user-1", "email": "user@corp.example"}

    async def provisioner(claims):
        created = await app.state.auth.create_key("ema-user")
        return await app.state.db.key_get(created["id"])

    app.state.mcp_oauth = MCPOAuthService(
        app.state.settings, app.state.db, app.state.auth,
        id_jag_verifier=verifier, id_jag_provisioner=provisioner)

    response = http_client.post("/oauth/token", data={
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "client_id": client_id,
        "assertion": "id-jag",
    })
    assert response.status_code == 200, response.text
    assert response.json()["token_type"].lower() == "bearer"


def test_ema_without_configuration_is_invalid_grant(http_client):
    from jiro.mcp.oauth import MCPOAuthService

    app = http_client.app
    client_id = _register(http_client)
    app.state.mcp_oauth = MCPOAuthService(
        app.state.settings, app.state.db, app.state.auth)
    response = http_client.post("/oauth/token", data={
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "client_id": client_id,
        "assertion": "id-jag",
    })
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_grant"


def test_discover_advertises_ema_only_when_configured(settings, monkeypatch):
    from jiro.mcp import JiroMCPServer

    server = JiroMCPServer(settings)
    caps = server._capabilities()["extensions"]
    assert EMA_EXTENSION not in caps

    monkeypatch.setitem(settings.raw.setdefault("auth", {}), "oidc",
                        {"corp": {"issuer": "https://idp"}})
    caps = server._capabilities()["extensions"]
    assert caps[EMA_EXTENSION]["grantProfile"] == ID_JAG_PROFILE
