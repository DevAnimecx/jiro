"""Tests for the budgeted context builder and its two front doors."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from jiro.context import build_context, parse_result_date, time_range_for
from jiro.models import OrganicResult, SearchResponse
from jiro.parametric.compress import estimate_tokens, truncate_text


class FakeOrchestrator:
    def __init__(self, settings, results):
        self.settings = settings
        self.results = results
        self.requests = []

    async def search(self, request, *, fresh: bool = False):
        self.requests.append(request)
        return SearchResponse(
            search_metadata={
                "engine": "fake",
                "engine_requested": request.engine,
                "status": "success",
                "cached": False,
            },
            organic_results=self.results,
        )


def _result(position, title, link, snippet, published=None):
    return OrganicResult(
        position=position,
        title=title,
        link=link,
        snippet=snippet,
        date=published,
    )


def _long(text: str, repeat: int = 12) -> str:
    return " ".join([text] * repeat)


@pytest.mark.asyncio
async def test_context_fits_budget_and_cites_every_source(settings):
    results = [
        _result(1, "Rust ownership", "https://example.com/rust",
                _long("Ownership prevents data races in safe Rust code.")),
        _result(2, "Borrow checker", "https://example.com/borrow",
                _long("The borrow checker enforces aliasing and mutability rules.")),
        _result(3, "Lifetimes", "https://example.com/lifetimes",
                _long("Lifetimes describe how long references remain valid.")),
    ]
    payload = await build_context(
        "rust ownership",
        orchestrator=FakeOrchestrator(settings, results),
        token_budget=300,
        max_sources=3,
        fetch_pages=False,
    )

    assert payload["budget"]["used"] <= 300
    assert payload["budget"]["used"] > 0
    assert payload["sources"]
    context = payload["context"]
    for source in payload["sources"]:
        assert source["url"] in context
        assert source["tokens"] > 0
    assert payload["search"]["engine"] == "fake"


@pytest.mark.asyncio
async def test_context_reads_pages_and_prefers_page_text(settings, monkeypatch):
    results = [_result(1, "A page", "https://example.com/a", "search snippet only")]

    async def fake_scrape(url, client, **kwargs):
        return {"content": "# Heading\n\nThe page body explains the topic in detail."}

    monkeypatch.setattr("jiro.extract.scrape_url", fake_scrape)
    payload = await build_context(
        "topic",
        orchestrator=FakeOrchestrator(settings, results),
        client=object(),
        token_budget=500,
        max_sources=1,
        fetch_pages=True,
        max_fetch=1,
    )

    assert payload["sources"][0]["fetched"] is True
    assert payload["sources"][0]["fetch_error"] is None
    assert "page body" in payload["context"]


@pytest.mark.asyncio
async def test_context_falls_back_to_snippet_when_fetch_fails(settings, monkeypatch):
    results = [_result(1, "A page", "https://example.com/a", "snippet survives")]

    async def failing_scrape(url, client, **kwargs):
        raise RuntimeError("blocked")

    monkeypatch.setattr("jiro.extract.scrape_url", failing_scrape)
    payload = await build_context(
        "topic",
        orchestrator=FakeOrchestrator(settings, results),
        client=object(),
        token_budget=400,
        max_sources=1,
        fetch_pages=True,
    )

    assert payload["sources"][0]["fetched"] is False
    assert payload["sources"][0]["fetch_error"] == "RuntimeError"
    assert "snippet survives" in payload["context"]


@pytest.mark.asyncio
async def test_context_applies_domain_and_freshness_filters(settings):
    fresh = (date.today() - timedelta(days=2)).isoformat()
    old = (date.today() - timedelta(days=120)).isoformat()
    results = [
        _result(1, "Fresh allowed", "https://github.com/a", "fresh github", fresh),
        _result(2, "Old allowed", "https://github.com/b", "old github", old),
        _result(3, "Excluded", "https://facebook.com/c", "facebook", fresh),
        _result(4, "Undated", "https://github.com/d", "undated github", None),
    ]
    orchestrator = FakeOrchestrator(settings, results)
    payload = await build_context(
        "github",
        orchestrator=orchestrator,
        token_budget=800,
        max_sources=8,
        fetch_pages=False,
        fresh_days=7,
        exclude_domains=["facebook.com"],
    )

    urls = [source["url"] for source in payload["sources"]]
    assert "https://github.com/a" in urls
    assert "https://github.com/d" in urls          # undated is kept and counted
    assert "https://github.com/b" not in urls      # outside the window
    assert "https://facebook.com/c" not in urls    # excluded domain
    assert payload["search"]["undated"] == 1
    assert orchestrator.requests[0].time_range == "week"
    assert any("dropped by the date window" in w for w in payload["warnings"])


def test_parse_result_date_handles_common_serp_shapes():
    assert parse_result_date("2026-11-29") == date(2026, 11, 29)
    assert parse_result_date("Nov 29, 2026") == date(2026, 11, 29)
    assert parse_result_date("29 November 2026") == date(2026, 11, 29)
    assert parse_result_date("2 days ago") is not None
    assert parse_result_date("") is None
    assert parse_result_date("sometime last week") is None


def test_time_range_buckets():
    assert time_range_for(None) == "any"
    assert time_range_for(1) == "day"
    assert time_range_for(7) == "week"
    assert time_range_for(30) == "month"
    assert time_range_for(365) == "year"
    assert time_range_for(1000) == "any"


def test_truncate_text_stays_within_budget():
    text = "\n\n".join(["A sentence about the subject."] * 40)
    cut = truncate_text(text, 40)
    assert estimate_tokens(cut) <= 40
    assert truncate_text(text, 0) == ""
    assert truncate_text("short", 100) == "short"


@pytest.fixture
def api(settings):
    from jiro.server.routers.context import router

    app = FastAPI()
    app.include_router(router)
    app.state.settings = settings
    app.state.auth = None
    app.state.db = None
    app.state.scraper_client = None
    app.state.orchestrator = FakeOrchestrator(settings, [
        _result(1, "Result", "https://example.com/1", "A snippet for the context.")
    ])
    with TestClient(app) as client:
        yield client


def test_context_endpoint_returns_a_context_block(api):
    response = api.post("/context", json={
        "query": "anything",
        "token_budget": 500,
        "fetch_pages": False,
    })
    assert response.status_code == 200
    body = response.json()
    assert body["query"] == "anything"
    assert "Result" in body["context"]
    assert body["budget"]["used"] <= 500


def test_context_endpoint_rejects_bad_input(api):
    assert api.post("/context", json={"query": "   "}).status_code == 422
    assert api.post("/context", json={"query": "x", "token_budget": 10}).status_code == 422
    assert api.post("/context", json={
        "query": "x", "start_date": "2026-13-01"
    }).status_code == 422
    assert api.post("/context", json={
        "query": "x", "start_date": "2026-12-01", "end_date": "2026-11-01"
    }).status_code == 422


def test_mcp_exposes_get_context(settings):
    from jiro.ai.tools import mcp_tools

    names = {tool["name"] for tool in mcp_tools()}
    assert "get_context" in names


@pytest.mark.asyncio
async def test_mcp_get_context_returns_text(settings):
    from jiro.mcp import JiroMCPServer

    server = JiroMCPServer(settings)
    server.orchestrator = FakeOrchestrator(settings, [
        _result(1, "Result", "https://example.com/1", "A snippet for the context.")
    ])
    server.client = None

    result = await server._call_tool({
        "name": "get_context",
        "arguments": {"query": "anything", "token_budget": 300, "fetch_pages": False},
    })
    text = result["content"][0]["text"]
    assert "Context for: anything" in text
    assert "Result" in text
