"""Live engine tests: Google, DuckDuckGo and Brave, one real query each.

These hit the network and are excluded from the default suite
(``-m "not network"``). CI runs them on pushes to ``main`` so a parser break is
caught within a day instead of at release time.

They assert shape, not ranking: engines reorder results constantly, and a test
that pins position 1 fails for reasons Jiro cannot fix. A blocked engine is
allowed as long as the response says so; a silent empty answer is not.
"""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from jiro.server import create_app

pytestmark = pytest.mark.network

ENGINES = ["google", "duckduckgo", "brave"]


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.mark.parametrize("engine", ENGINES)
def test_live_engine_returns_usable_results(client, engine: str) -> None:
    response = client.get(
        "/search.json",
        params={"q": "python asyncio gather", "engine": engine, "num": 3},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    metadata = payload.get("search_metadata") or {}
    results = payload.get("organic_results") or []

    if not results:
        # Empty is only acceptable when the response admits what happened.
        assert metadata.get("skipped_engines"), metadata
        return

    assert metadata.get("engine"), metadata
    assert any(item.get("link", "").startswith("http") for item in results), results[:2]


@pytest.mark.parametrize("engine", ENGINES)
def test_live_engine_has_a_title_and_snippet(client, engine: str) -> None:
    response = client.get(
        "/search.json",
        params={"q": "sqlite wal mode", "engine": engine, "num": 2},
    )
    assert response.status_code == 200, response.text
    results = response.json().get("organic_results") or []
    if not results:
        pytest.skip(f"{engine} returned nothing today")
    first = results[0]
    assert first.get("title")
    assert first.get("snippet") is not None
