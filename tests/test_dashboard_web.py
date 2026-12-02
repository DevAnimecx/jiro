"""The local web dashboard must not advertise a stale version."""

from __future__ import annotations

import httpx
from starlette.testclient import TestClient

from jiro import __version__, dashboard
from jiro.dashboard import DASHBOARD_HTML, create_dashboard_app


def test_dashboard_stamps_the_current_version() -> None:
    assert f"v{__version__}" in DASHBOARD_HTML
    assert "v0.4.0" not in DASHBOARD_HTML
    assert "v0.3" not in DASHBOARD_HTML


def test_dashboard_app_serves_the_panel() -> None:
    with TestClient(create_dashboard_app()) as client:
        response = client.get("/")
    assert response.status_code == 200
    assert "Jiro Dashboard" in response.text


def test_proxy_forwards_key_body_and_status(monkeypatch) -> None:
    seen = {}

    async def fake_post(url, body, headers):
        seen["url"] = url
        seen["body"] = body
        seen["headers"] = headers
        return httpx.Response(429, json={"detail": "slow down"})

    monkeypatch.setattr(dashboard, "_post_json", fake_post)
    with TestClient(create_dashboard_app("http://api.test")) as client:
        response = client.post(
            "/api/search",
            json={"q": "x"},
            headers={"X-API-Key": "jsk_test"},
        )

    assert seen["url"] == "http://api.test/search"
    assert seen["body"] == {"q": "x"}
    assert seen["headers"]["X-API-Key"] == "jsk_test"
    assert response.status_code == 429
    assert response.json()["detail"] == "slow down"


def test_proxy_uses_the_environment_key(monkeypatch) -> None:
    async def fake_post(url, body, headers):
        assert headers["X-API-Key"] == "jsk_env"
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(dashboard, "_post_json", fake_post)
    monkeypatch.setenv("JIRO_API_KEY", "jsk_env")
    with TestClient(create_dashboard_app("http://api.test")) as client:
        response = client.post("/api/search", json={"q": "x"})
    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_proxy_reports_an_unreachable_api(monkeypatch) -> None:
    async def fake_post(url, body, headers):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(dashboard, "_post_json", fake_post)
    with TestClient(create_dashboard_app("http://api.test")) as client:
        response = client.post("/api/search", json={"q": "x"})
    assert response.status_code == 502
    assert "unreachable" in response.json()["detail"]


def test_proxy_preserves_a_non_json_error(monkeypatch) -> None:
    async def fake_post(url, body, headers):
        return httpx.Response(502, text="<html>bad gateway</html>")

    monkeypatch.setattr(dashboard, "_post_json", fake_post)
    with TestClient(create_dashboard_app("http://api.test")) as client:
        response = client.post("/api/search", json={"q": "x"})
    assert response.status_code == 502
    assert "bad gateway" in response.json()["detail"]


def test_proxy_rejects_a_non_json_body(monkeypatch) -> None:
    async def fake_post(url, body, headers):  # pragma: no cover - must not run
        raise AssertionError("upstream should not be called")

    monkeypatch.setattr(dashboard, "_post_json", fake_post)
    with TestClient(create_dashboard_app("http://api.test")) as client:
        response = client.post(
            "/api/search",
            content="not json",
            headers={"Content-Type": "application/json"},
        )
    assert response.status_code == 400


def test_compose_dashboard_is_reachable_inside_the_network() -> None:
    """The dashboard defaults to loopback; the published port needs 0.0.0.0."""
    import yaml
    from pathlib import Path

    compose = yaml.safe_load(
        (Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text(
            encoding="utf-8"
        )
    )
    env = compose["services"]["dashboard"]["environment"]
    assert "JIRO_DASHBOARD_HOST=0.0.0.0" in env
    assert compose["services"]["dashboard"]["depends_on"] == ["jiro"]
