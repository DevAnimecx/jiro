"""The local web dashboard must not advertise a stale version."""

from __future__ import annotations

from jiro import __version__
from jiro.dashboard import DASHBOARD_HTML, create_dashboard_app


def test_dashboard_stamps_the_current_version() -> None:
    assert f"v{__version__}" in DASHBOARD_HTML
    assert "v0.4.0" not in DASHBOARD_HTML
    assert "v0.3" not in DASHBOARD_HTML


def test_dashboard_app_serves_the_panel() -> None:
    from starlette.testclient import TestClient

    with TestClient(create_dashboard_app()) as client:
        response = client.get("/")
    assert response.status_code == 200
    assert "Jiro Dashboard" in response.text
