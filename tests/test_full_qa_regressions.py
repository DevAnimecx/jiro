"""Regressions for bugs found by the 2026-12-18 whole-product QA sweep.

Each test maps to a live failure observed against the installed binary/server:

* explicit missing --config silently ignored
* memory forget --memory-id <missing> reported one removal
* thread status <missing> escaped as a traceback instead of a clean error
* connect --list --json printed a human table
* network discover --json printed human text when mDNS was unavailable
* scrape --format json / --format bogus misbehaved
* ask --json prefixed JSON with a Rich tip on stdout
* parallel search crashed with TypeError (HTTP 500) and ignored num_engines
* MCP initialize crashed under configured logging (reserved LogRecord key)
"""

from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner


def _pure_json(text: str):
    """Parse the JSON object/array embedded in CLI output."""
    text = text.strip()
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    assert start >= 0, f"no JSON in output: {text[:300]!r}"
    end = max(text.rfind("}"), text.rfind("]")) + 1
    return json.loads(text[start:end])


def _tmp_config(tmp_path, *, name="config.yaml", extra=""):
    cfg = tmp_path / name
    cfg.write_text(
        "\n".join([
            "db:",
            f"  path: {json.dumps(str(tmp_path / 'jiro.db'))}",
            "cache:",
            "  type: memory",
            "auth:",
            "  enabled: false",
            "logging:",
            "  level: critical",
            f"  file: {json.dumps(str(tmp_path / 'jiro.log'))}",
            extra,
        ]),
        encoding="utf-8",
    )
    return cfg


# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------
def test_missing_explicit_config_raises_config_not_found(tmp_path):
    from jiro.config import ConfigNotFoundError, Settings

    missing = str(tmp_path / "nope.yaml")
    with pytest.raises(ConfigNotFoundError):
        Settings.load(missing)


def test_cli_missing_config_is_clean_usage_error(tmp_path):
    from jiro.cli import app

    missing = str(tmp_path / "nope.yaml")
    result = CliRunner().invoke(app, ["config", "show", "--config", missing])
    assert result.exit_code == 2, result.output
    assert "Config file not found" in result.output
    assert "Traceback" not in result.output


# --------------------------------------------------------------------------
# Memory forget
# --------------------------------------------------------------------------
def test_memory_forget_missing_id_reports_zero_removed(tmp_path, monkeypatch):
    from jiro.cli_memory import memory_app

    cfg = _tmp_config(tmp_path)
    monkeypatch.setenv("JIRO_CONFIG", str(cfg))
    result = CliRunner().invoke(
        memory_app, ["forget", "--memory-id", "mem_does_not_exist", "--json"])
    assert result.exit_code == 0, result.output
    payload = _pure_json(result.output)
    assert payload["removed"]["memories"] == 0


# --------------------------------------------------------------------------
# Threads
# --------------------------------------------------------------------------
def test_thread_status_missing_is_clean_error(tmp_path, monkeypatch):
    from jiro import cli_thread

    cfg = _tmp_config(tmp_path)
    monkeypatch.setenv("JIRO_CONFIG", str(cfg))
    result = CliRunner().invoke(
        cli_thread.thread_app, ["status", "thr_missing", "--json"])
    assert result.exit_code == 1
    assert "no such thread" in result.output
    assert "Traceback" not in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)


# --------------------------------------------------------------------------
# Connect / network JSON
# --------------------------------------------------------------------------
def test_connect_list_json_is_valid_json():
    from jiro.cli import app

    result = CliRunner().invoke(app, ["connect", "--list", "--json"])
    assert result.exit_code == 0, result.output
    clients = _pure_json(result.output)
    assert isinstance(clients, list) and clients
    ids = {item["id"] for item in clients}
    assert {"claude", "cursor", "opencode"}.issubset(ids)


def test_network_discover_json_when_mdns_unavailable(monkeypatch):
    from jiro.a2a import cli as a2a_cli

    async def _none(_timeout):
        return []

    monkeypatch.setattr(a2a_cli, "discover_mdns", _none)
    monkeypatch.setattr(a2a_cli, "mdns_available", lambda: False)
    result = CliRunner().invoke(
        a2a_cli.network_app, ["discover", "--timeout", "0.2", "--json"])
    assert result.exit_code == 0, result.output
    payload = _pure_json(result.output)
    assert payload["urls"] == []
    assert payload["mdns_available"] is False
    assert "mDNS unavailable" in payload["message"]


# --------------------------------------------------------------------------
# Scrape formats
# --------------------------------------------------------------------------
def test_scrape_response_accepts_structured_json_content():
    from jiro.models import ScrapeResponse

    resp = ScrapeResponse(
        url="https://example.com",
        title="Example Domain",
        content={"markdown": "# Example", "text": "Example", "json_ld": []},
    )
    assert resp.model_dump()["content"]["markdown"] == "# Example"


def test_scrape_invalid_format_is_clean_usage_error():
    from jiro.cli import app

    result = CliRunner().invoke(
        app, ["scrape", "https://example.com", "--format", "bogus"])
    assert result.exit_code == 2, result.output
    assert "Unsupported format" in result.output
    assert "Traceback" not in result.output


# --------------------------------------------------------------------------
# ask --json keeps stdout clean
# --------------------------------------------------------------------------
def test_ask_json_stdout_has_no_tip(monkeypatch):
    from jiro import cli as cli_mod

    def fake_ask(query, max_sources, json_output, config):
        print(json.dumps({"answer": "ok", "citations": []}))

    monkeypatch.setattr(cli_mod, "_run_ai_ask", fake_ask)
    result = CliRunner().invoke(
        cli_mod.app, ["ask", "what is python", "--json"])
    assert result.exit_code == 0, result.output
    stdout = getattr(result, "stdout", result.output)
    payload = json.loads(stdout.strip())
    assert payload["answer"] == "ok"


# --------------------------------------------------------------------------
# Parallel search
# --------------------------------------------------------------------------
def test_search_parallel_merges_without_crashing():
    from jiro.models import OrganicResult, SearchRequest, SearchResponse
    from jiro.scraping.engines import SearchOrchestrator

    class FakeCache:
        def __init__(self):
            self.store = {}

        async def get(self, key):
            return None

        async def put(self, key, value, **kwargs):
            self.store[key] = value

    class FakeEngine:
        name = ""
        types = ("web",)
        results = []
        error = None

        def __init__(self, client, settings):
            pass

        async def search(self, req):
            if self.error:
                raise self.error
            return SearchResponse(
                search_metadata={"engine": self.name},
                organic_results=[
                    OrganicResult(position=i + 1, title=t, link=link)
                    for i, (t, link) in enumerate(self.results)
                ],
            )

    def make_engine(name, results, error=None):
        return type(f"Eng_{name}", (FakeEngine,), {
            "name": name, "results": results, "error": error})

    engines = {
        "eng_a": make_engine("eng_a", [
            ("A1", "https://a1.example/page"),
            ("A2", "https://a2.example/page"),
        ]),
        "eng_b": make_engine("eng_b", [
            ("A1 duplicate", "https://a1.example/page"),
            ("B1", "https://b1.example/page"),
        ]),
        "eng_c": make_engine("eng_c", [], RuntimeError("blocked")),
    }

    class FakeRegistry:
        def get(self, name):
            return engines[name]

    fake = SimpleNamespace(
        registry=FakeRegistry(),
        client=None,
        settings=None,
        cache=FakeCache(),
        semantic=None,
        _select_engines_for_query=lambda q, e: ["eng_a", "eng_b", "eng_c"],
        _cache_key=lambda kind, req: f"{kind}:{req.q}",
        _apply_filters=lambda req, res: res,
    )
    req = SearchRequest(q="parallel coverage", engine="auto", num=5)
    result = asyncio.run(SearchOrchestrator.search_parallel(
        fake, req, fresh=True, num_engines=3))

    links = [item.link for item in result.organic_results]
    assert links == [
        "https://a1.example/page",
        "https://a2.example/page",
        "https://b1.example/page",
    ]
    assert result.search_metadata["parallel_search"] is True
    assert result.search_metadata["engines_queried"] == ["eng_a", "eng_b"]
    assert result.search_metadata["skipped_engines"][0]["engine"] == "eng_c"
    assert fake.cache.store


def test_search_route_forwards_num_engines_to_parallel(settings):
    from starlette.testclient import TestClient

    from jiro.models import OrganicResult, SearchResponse
    from jiro.server import create_app
    from jiro.server import deps

    class FakeOrchestrator:
        robots = None

        def __init__(self):
            self.calls = []

        async def search_parallel(self, req, *, fresh=False, num_engines=3):
            self.calls.append((req.parallel, req.num_engines, num_engines))
            return SearchResponse(
                search_metadata={"engine": "duckduckgo", "cached": False},
                organic_results=[
                    OrganicResult(position=1, title="X", link="https://x.example")],
            )

    fake = FakeOrchestrator()
    app = create_app(settings)
    app.dependency_overrides[deps.get_orchestrator] = lambda: fake
    with TestClient(app) as client:
        get_resp = client.get("/search.json", params={
            "q": "route coverage", "engine": "auto", "num": 2,
            "parallel": "true", "num_engines": 2,
        })
        post_resp = client.post("/search", json={
            "q": "route coverage", "engine": "auto", "num": 2,
            "parallel": True, "num_engines": 4,
        })
    assert get_resp.status_code == 200, get_resp.text
    assert post_resp.status_code == 200, post_resp.text
    assert fake.calls == [(True, 2, 2), (True, 4, 4)]


# --------------------------------------------------------------------------
# MCP logging
# --------------------------------------------------------------------------
def test_mcp_initialize_logging_does_not_raise_reserved_key(settings):
    from jiro.mcp import JiroMCPServer

    records = []

    class Capture(logging.Handler):
        def emit(self, record):
            records.append(record)

    logger = logging.getLogger("jiro.mcp")
    old_level = logger.level
    handler = Capture()
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    try:
        server = JiroMCPServer(settings)
        resp = asyncio.run(server.dispatch({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"clientInfo": {"name": "qa-log-test", "version": "1.0"}},
        }))
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)

    assert "error" not in resp, resp
    assert resp["result"]["serverInfo"]["name"] == "jiro"
    connected = [r for r in records if r.getMessage() == "client connected"]
    assert connected
    assert getattr(connected[0], "client_name", None) == "qa-log-test"


# --------------------------------------------------------------------------
# Lightweight catalogs stay in sync with live registries
# --------------------------------------------------------------------------
def test_engine_catalog_matches_live_registry():
    from jiro.scraping.engine_catalog import (
        BUILTIN_ENGINE_NAMES, ENGINE_BASE_URLS, ENGINE_DESCRIPTIONS,
        ENGINE_TYPES, engine_info,
    )
    from jiro.scraping.engines import ENGINE_BASE_URLS as LIVE_BASE_URLS
    from jiro.scraping.engines import _build_registry

    registry = _build_registry()
    names = registry.names()
    assert list(names) == sorted(BUILTIN_ENGINE_NAMES)
    assert len(BUILTIN_ENGINE_NAMES) == len(set(BUILTIN_ENGINE_NAMES))
    info = engine_info()
    assert [row["name"] for row in info] == names
    for row in info:
        cls = registry.get(row["name"])
        assert row["types"] == list(cls.types)
        assert ENGINE_TYPES[row["name"]] == list(cls.types)
        assert row["description"] == ENGINE_DESCRIPTIONS[row["name"]]
        assert ENGINE_BASE_URLS[row["name"]] == LIVE_BASE_URLS[row["name"]]


def test_social_catalog_matches_live_registry():
    from jiro.scraping.social import registry as live_registry
    from jiro.scraping.social_catalog import SOCIAL_PLATFORMS, social_platforms

    live = live_registry.list_platforms()
    assert social_platforms() == live
    # Returned rows are copies: mutating them must not corrupt the catalog.
    rows = social_platforms()
    rows[0]["platform"] = "mutated"
    rows[0]["supported_actions"].append("hacked")
    assert social_platforms() == live
    assert len(SOCIAL_PLATFORMS) == 12


def test_json_status_engines_and_social_platforms_parse():
    from jiro import cli as cli_mod

    runner = CliRunner()
    for args in (["engines", "--json"], ["status", "--json"],
                 ["social", "platforms", "--json"]):
        result = runner.invoke(cli_mod.app, args)
        assert result.exit_code == 0, (args, result.output)
        stdout = getattr(result, "stdout", result.output)
        payload = json.loads(stdout.strip())
        assert payload


def test_search_web_defaults_to_configured_engine(tmp_path, monkeypatch):
    from jiro import cli as cli_mod

    cfg = tmp_path / "config.yaml"
    cfg.write_text("scraping:\n  default_engine: duckduckgo\n", encoding="utf-8")
    seen = {}

    async def fake_cli_search(q, engine, *args, **kwargs):
        seen["engine"] = engine

    monkeypatch.setattr(cli_mod, "_cli_search", fake_cli_search)
    result = CliRunner().invoke(
        cli_mod.app, ["search", "web", "python", "--config", str(cfg)])
    assert result.exit_code == 0, result.output
    assert seen["engine"] == "duckduckgo"


# --------------------------------------------------------------------------
# Hacker News search normalizes Algolia hits without per-item Firebase calls
# --------------------------------------------------------------------------
def test_hackernews_search_normalizes_algolia_hits_without_firebase():
    from jiro.scraping.social.hackernews import HackerNewsScraper

    scraper = HackerNewsScraper(None, None)
    calls = []

    async def fake_fetch(url, **kwargs):
        calls.append((url, kwargs))
        return {"hits": [
            {"objectID": "101", "title": "UV story",
             "url": "https://example.com/uv", "author": "alice",
             "points": 42, "num_comments": 7,
             "created_at": "2025-10-29T18:57:29Z",
             "created_at_i": 1761764249,
             "story_text": None, "comment_text": None,
             "_tags": ["story", "author_alice", "story_101"]},
            {"objectID": "202", "title": "Comment on UV", "url": None,
             "author": "bob", "points": None, "num_comments": None,
             "created_at": "2025-10-29T19:00:00Z",
             "created_at_i": 1761764400,
             "story_text": None, "comment_text": "Great writeup",
             "_tags": ["comment", "author_bob", "story_101"]},
        ]}

    async def boom(*args, **kwargs):
        raise AssertionError("Firebase per-item fetch must not run for search")

    scraper._fetch_json = fake_fetch
    scraper._get_items_batch = boom
    results = asyncio.run(scraper.search("uv", limit=5))

    assert len(results) == 2
    assert results[0]["url"] == "https://news.ycombinator.com/item?id=101"
    assert results[0]["data"]["id"] == "101"
    assert results[0]["data"]["text"] == "UV story"
    assert results[0]["data"]["author"]["username"] == "alice"
    assert results[0]["data"]["engagement"]["likes"] == 42
    assert results[0]["data"]["engagement"]["comments"] == 7
    assert results[0]["data"]["media"][0]["url"] == "https://example.com/uv"
    assert results[1]["type"] == "comment"
    assert results[1]["data"]["text"] == "Great writeup"
    assert len(calls) == 1 and calls[0][0].endswith("/search")


def test_hackernews_search_zero_limit_makes_no_request():
    from jiro.scraping.social.hackernews import HackerNewsScraper

    scraper = HackerNewsScraper(None, None)

    async def fail(*args, **kwargs):
        raise AssertionError("limit=0 must not make a network request")

    scraper._fetch_json = fail
    assert asyncio.run(scraper.search("x", limit=0)) == []


def test_check_update_survives_lazy_console(monkeypatch):
    """The lazy console proxy must satisfy Rich's context-manager protocol."""
    from jiro import __version__
    from jiro import cli as cli_mod

    def fake_run(cmd, *args, **kwargs):
        if "pip" in cmd:
            return SimpleNamespace(
                returncode=0, stdout=f"Latest: {__version__}\n", stderr="")
        raise AssertionError(f"unexpected subprocess: {cmd}")

    monkeypatch.setattr(cli_mod.subprocess, "run", fake_run)
    result = CliRunner().invoke(cli_mod.app, ["check-update"])
    assert result.exit_code == 0, result.output
    assert "Already up to date" in result.output
