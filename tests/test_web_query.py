"""Tests for the web-as-database query surface (T8)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from jiro.ai.tools import mcp_tools
from jiro.mcp.server import JiroMCPServer
from jiro.query.config import WebQueryConfig, web_query_config
from jiro.query.errors import (
    WebQueryDisabledError,
    WebQueryParseError,
)
from jiro.query.executor import WebQueryExecutor
from jiro.query.parser import parse, tokenize
from jiro.query.planner import plan_query
from jiro.query.schema import WebQueryResult

EXAMPLE_SQL = """SELECT facts, sources, confidence
FROM web
WHERE topic = 'Indian startup funding Q4 2026'
  AND freshness < 7d
  AND trust > 0.8
  AND domain NOT IN ('twitter.com', 'instagram.com')
ORDER BY relevance DESC
LIMIT 10"""

NOW = 1796083200.0  # 2026-12-01T00:00:00Z

ROWS = [
    ("Indian startup funding hits $4.2B in Q4 2026", "https://techcrunch.com/a",
     "Indian startups raised $4.2 billion in Q4 2026. That is up 18 percent from the previous quarter.",
     "2026-11-28"),
    ("Tiger Global leads $120M round in Bengaluru SaaS startup",
     "https://economictimes.indiatimes.com/b",
     "Tiger Global led a $120 million Series C round in a Bengaluru SaaS startup. The deal closed on November 27, 2026.",
     "2026-11-27"),
    ("Sequoia backs fintech with $85M", "https://yourstory.com/c",
     "Sequoia India backed a fintech startup with $85 million in Q4 2026. The company confirmed the round.",
     "2026-11-26"),
    ("Accel closes new $650M India fund", "https://livemint.com/d",
     "Accel closed a new $650 million India fund. The fund will back early-stage startups in 2027.",
     "2026-11-25"),
    ("Indian SaaS exports cross $20B", "https://business-standard.com/e",
     "Indian SaaS exports crossed $20 billion in 2026. Nasscom published the estimate this week.",
     "2026-11-26"),
    ("Peak XV leads $60M growth round", "https://inc42.com/f",
     "Peak XV Partners led a $60 million growth round in a Mumbai fintech. The round values the company at $700 million.",
     "2026-11-29"),
    ("Blume Ventures closes $250M fund", "https://entrackr.com/g",
     "Blume Ventures closed a $250 million fund for Indian startups. The firm plans 30 early-stage bets.",
     "2026-11-30"),
    ("Twitter chatter about funding", "https://twitter.com/x",
     "People are talking about Indian startup funding in Q4 2026.",
     "2026-11-29"),
    ("Low trust blog on funding", "https://lowtrust.example/h",
     "Indian startup funding reached a new high in Q4 2026, a blog claims.",
     "2026-11-28"),
    ("Old funding story", "https://techcrunch.com/old",
     "Startups raised $1 billion in Q4 2025, according to an old report.",
     "2026-10-01"),
    ("No date story", "https://example.com/nodate",
     "Indian startup funding reached a new high in Q4 2026, analysts said.",
     ""),
]

TRUST = {
    "techcrunch.com": 0.9,
    "economictimes.indiatimes.com": 0.85,
    "yourstory.com": 0.9,
    "livemint.com": 0.88,
    "business-standard.com": 0.9,
    "inc42.com": 0.86,
    "entrackr.com": 0.84,
    "twitter.com": 0.95,
    "lowtrust.example": 0.2,
}


class FakeTrust:
    def __init__(self, scores: Optional[Dict[str, float]] = None) -> None:
        self.scores = scores or {}
        self.calls: List[str] = []

    async def get(self, domain: str, *, owner_key_id: Optional[str] = None):
        self.calls.append(domain)
        score = self.scores.get(domain, 0.5)
        return SimpleNamespace(score=score, known=domain in self.scores)


class FakeOrchestrator:
    def __init__(self, rows: Optional[List[Any]] = None,
                 error: Optional[BaseException] = None) -> None:
        self.rows = ROWS if rows is None else rows
        self.error = error
        self.calls: List[Any] = []

    async def search(self, request: Any) -> Any:
        self.calls.append(request)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            search_metadata={"engine": "google"},
            organic_results=[
                {"position": index, "title": title, "link": link,
                 "snippet": snippet, "date": date}
                for index, (title, link, snippet, date) in enumerate(
                    self.rows, start=1)
            ],
        )


class ParallelOrchestrator(FakeOrchestrator):
    def __init__(self, rows: Optional[List[Any]] = None) -> None:
        super().__init__(rows)
        self.parallel_calls: List[Any] = []

    async def search_parallel(self, request: Any, *, num_engines: int = 3) -> Any:
        self.parallel_calls.append((request, num_engines))
        response = await self.search(request)
        response.search_metadata["engines_queried"] = [
            "google", "bing", "brave"][:num_engines]
        return response


def _executor(
    settings=None,
    *,
    orchestrator: Optional[FakeOrchestrator] = None,
    trust: Any = None,
    config: Optional[WebQueryConfig] = None,
    fetcher: Any = None,
) -> WebQueryExecutor:
    return WebQueryExecutor(
        settings,
        orchestrator or FakeOrchestrator(),
        scraper=fetcher,
        trust=trust if trust is not None else FakeTrust(TRUST),
        config=config or web_query_config(fetch_top=0),
        clock=lambda: NOW,
    )


# --------------------------------------------------------------- parsing


def test_example_query_parses() -> None:
    spec = parse(EXAMPLE_SQL)
    assert spec.topic == "Indian startup funding Q4 2026"
    assert spec.select == ("facts", "sources", "confidence")
    assert spec.freshness_bound == ("<", 7.0)
    assert spec.trust_bound == (">", 0.8)
    assert spec.domains(include=False) == ["twitter.com", "instagram.com"]
    assert spec.order_by == "relevance"
    assert spec.descending is True
    assert spec.limit == 10
    assert spec.engine == "auto"


@pytest.mark.parametrize("sql", [
    "SELECT facts FROM web WHERE topic = 'a'",
    "select * from web where topic = \"quoted topic\"",
    "SELECT facts, confidence FROM web WHERE topic = 'a' ORDER BY trust ASC LIMIT 5;",
    "SELECT facts FROM web WHERE topic = 'a' AND freshness < 24h",
    "SELECT facts FROM web WHERE topic = 'a' AND freshness <= 2 weeks",
    "SELECT facts FROM web WHERE topic = 'a' AND freshness > 30d AND trust >= 0.5",
    "SELECT facts FROM web WHERE topic = 'a' AND domain IN ('example.com')",
    "SELECT facts FROM web WHERE topic = 'a' AND domain NOT IN ('a.com', 'b.com')",
    "SELECT facts FROM web WHERE topic = 'a' AND engine = google",
    "SELECT trust, freshness, domain, url, title, snippet, engine, observed_at"
    " FROM web WHERE topic = 'a' ORDER BY freshness DESC LIMIT 100",
    "SELECT facts FROM web WHERE topic = 'Robert''s funding'",
    "SELECT facts FROM web WHERE topic = 'a' AND trust = 1",
])
def test_standard_queries_parse(sql: str) -> None:
    spec = parse(sql)
    assert spec.topic
    assert spec.limit >= 1
    assert spec.order_by in ("relevance", "freshness", "trust", "confidence")


def test_tokenizer_handles_escaped_quotes() -> None:
    tokens = tokenize("SELECT facts FROM web WHERE topic = 'it''s fine'")
    strings = [token.value for token in tokens if token.kind == "string"]
    assert strings == ["it's fine"]


def test_plan_maps_freshness_to_engine_time_range() -> None:
    assert plan_query(parse(
        "SELECT facts FROM web WHERE topic = 'a' AND freshness < 1d"
    )).time_range == "day"
    assert plan_query(parse(
        "SELECT facts FROM web WHERE topic = 'a' AND freshness < 7d"
    )).time_range == "week"
    assert plan_query(parse(
        "SELECT facts FROM web WHERE topic = 'a' AND freshness < 21d"
    )).time_range == "month"
    assert plan_query(parse(
        "SELECT facts FROM web WHERE topic = 'a' AND freshness < 100d"
    )).time_range == "year"
    assert plan_query(parse(
        "SELECT facts FROM web WHERE topic = 'a'"
    )).time_range == "any"


def test_plan_caps_limit_and_fans_out() -> None:
    spec = parse(
        "SELECT facts FROM web WHERE topic = 'a' LIMIT 100")
    plan = plan_query(spec, web_query_config(max_limit=20, fetch_top=2))
    assert plan.limit == 20
    assert plan.num >= 10
    assert plan.fetch_top == 2
    assert plan.parallel is True


def test_plan_uses_config_default_limit_only_when_omitted() -> None:
    config = web_query_config(default_limit=7)
    implicit = plan_query(
        parse("SELECT facts FROM web WHERE topic = 'a'"), config)
    explicit = plan_query(
        parse("SELECT facts FROM web WHERE topic = 'a' LIMIT 3"), config)
    assert implicit.limit == 7
    assert explicit.limit == 3


def test_plan_excludes_domains() -> None:
    spec = parse(
        "SELECT facts FROM web WHERE topic = 'a'"
        " AND domain NOT IN ('twitter.com')")
    plan = plan_query(spec)
    assert plan.exclude_domains == ["twitter.com"]
    assert plan.include_domains == []


@pytest.mark.parametrize("sql,needle", [
    ("SELECT nope FROM web WHERE topic = 'a'", "expected one of"),
    ("SELECT facts FROM web", "topic"),
    ("SELECT facts FROM web WHERE topic = 'a' AND freshness < 7q", "s, m, h"),
    ("SELECT facts FROM web WHERE topic = 'a' AND freshness < 7 bananas", "unknown duration unit"),
    ("SELECT facts FROM web WHERE topic = 'a' OR trust > 0.5", "OR is not supported"),
    ("SELECT facts FROM web WHERE topic = 'a' LIMIT 500", "between 1 and 100"),
    ("SELECT facts FROM web WHERE topic = 'a", "unterminated string"),
    ("SELECT facts FROM web WHERE topic = 'a' AND nope = 1", "unknown condition"),
    ("", "query is empty"),
    ("SELECT facts FROM web WHERE topic = 'a' AND trust > 2", "between 0 and 1"),
])
def test_parse_errors_are_helpful(sql: str, needle: str) -> None:
    with pytest.raises(WebQueryParseError) as caught:
        parse(sql)
    exc = caught.value
    assert exc.details["position"] is not None
    assert exc.details["hint"]
    text = str(exc)
    assert needle.lower() in text.lower()
    assert "Traceback" not in text


def test_parse_rejects_or_with_guidance() -> None:
    with pytest.raises(WebQueryParseError) as caught:
        parse("SELECT facts FROM web WHERE topic = 'a' OR topic = 'b'")
    assert "combine conditions with AND" in str(caught.value)


def test_parse_treats_sql_injection_as_literal() -> None:
    spec = parse(
        "SELECT facts FROM web WHERE topic = 'x''; DROP TABLE users; --'")
    assert spec.topic == "x'; DROP TABLE users; --"


def test_config_clamps_values() -> None:
    config = web_query_config(max_limit=500, default_limit=1000,
                              fetch_top=99, max_tokens=10, parallel_engines=0)
    assert config.max_limit == 100
    assert config.default_limit == 100
    assert config.fetch_top == 10
    assert config.max_tokens == 200
    assert config.parallel_engines == 1


# --------------------------------------------------------------- execution


@pytest.mark.asyncio
async def test_example_query_returns_five_facts_with_sources() -> None:
    result = await _executor().run(EXAMPLE_SQL)
    assert len(result.facts) >= 5
    assert result.confidence > 0
    for fact in result.facts:
        assert fact.text
        assert fact.sources
        assert fact.source_ids
        assert 0.0 <= fact.confidence <= 1.0
        assert fact.domain
        assert fact.url.startswith("http")
        assert fact.url in fact.sources
        assert fact.observed_at
    assert result.sources
    for source in result.sources:
        assert source.url.startswith("http")
        assert source.trust is not None
        assert source.freshness_days is not None
    assert result.plan is not None
    assert result.plan.limit == 10
    assert result.diagnostics["results"] == len(ROWS)
    assert "twitter.com" in result.plan.exclude_domains


@pytest.mark.asyncio
async def test_freshness_filter_removes_old_and_undated() -> None:
    result = await _executor().run(EXAMPLE_SQL)
    for fact in result.facts:
        assert fact.freshness_days is not None
        assert fact.freshness_days < 7
    domains = {fact.domain for fact in result.facts}
    assert "techcrunch.com" in domains
    assert "example.com" not in domains
    assert result.diagnostics["excluded"]["freshness"] == 1
    assert result.diagnostics["excluded"]["undated"] == 1
    assert "undated_results_excluded" in result.gaps


@pytest.mark.asyncio
async def test_trust_filter_uses_trust_graph() -> None:
    trust = FakeTrust(TRUST)
    result = await _executor(trust=trust).run(EXAMPLE_SQL)
    assert trust.calls
    assert "lowtrust.example" not in {fact.domain for fact in result.facts}
    for fact in result.facts:
        assert fact.trust is not None
        assert fact.trust > 0.8
        assert fact.trust_known is True
    assert result.diagnostics["excluded"]["trust"] == 1


@pytest.mark.asyncio
async def test_trust_filter_accepts_real_trust_store(settings, db) -> None:
    from jiro.memory.trust import TrustStore

    store = TrustStore(db)
    for domain in ("techcrunch.com", "yourstory.com",
                   "business-standard.com", "inc42.com",
                   "entrackr.com", "economictimes.indiatimes.com"):
        await store.record(domain, outcome="good", verified=True, weight=5.0)
    result = await _executor(trust=store).run(EXAMPLE_SQL)
    assert result.facts
    domains = {fact.domain for fact in result.facts}
    assert domains <= {
        "techcrunch.com", "yourstory.com", "business-standard.com",
        "inc42.com", "entrackr.com", "economictimes.indiatimes.com"}
    for fact in result.facts:
        assert fact.trust is not None
        assert fact.trust > 0.8


@pytest.mark.asyncio
async def test_domain_filter_in_and_out() -> None:
    excluded = await _executor().run(
        "SELECT facts FROM web WHERE topic = 'funding'"
        " AND domain NOT IN ('techcrunch.com') LIMIT 20")
    assert "techcrunch.com" not in {fact.domain for fact in excluded.facts}

    included = await _executor().run(
        "SELECT facts FROM web WHERE topic = 'funding'"
        " AND domain IN ('techcrunch.com', 'yourstory.com') LIMIT 20")
    assert {fact.domain for fact in included.facts} <= {
        "techcrunch.com", "yourstory.com"}
    assert included.facts


@pytest.mark.asyncio
async def test_order_by_trust_confidence_and_freshness() -> None:
    by_trust = await _executor().run(
        "SELECT facts FROM web WHERE topic = 'funding'"
        " ORDER BY trust DESC LIMIT 20")
    scores = [fact.trust for fact in by_trust.facts]
    assert scores == sorted(scores, reverse=True)

    by_confidence = await _executor().run(
        "SELECT facts FROM web WHERE topic = 'funding'"
        " ORDER BY confidence ASC LIMIT 20")
    confidences = [fact.confidence for fact in by_confidence.facts]
    assert confidences == sorted(confidences)

    by_freshness = await _executor().run(
        "SELECT facts FROM web WHERE topic = 'funding'"
        " AND freshness < 7d ORDER BY freshness DESC LIMIT 20")
    ages = [fact.freshness_days for fact in by_freshness.facts]
    assert ages == sorted(ages)


@pytest.mark.asyncio
async def test_limit_is_respected() -> None:
    result = await _executor().run(
        "SELECT facts FROM web WHERE topic = 'funding' LIMIT 3")
    assert len(result.facts) <= 3


@pytest.mark.asyncio
async def test_auto_plan_uses_parallel_fan_out() -> None:
    orchestrator = ParallelOrchestrator()
    result = await _executor(
        orchestrator=orchestrator,
        config=web_query_config(fetch_top=0, parallel_engines=3),
    ).run(EXAMPLE_SQL)
    assert orchestrator.parallel_calls
    request, num_engines = orchestrator.parallel_calls[0]
    assert num_engines == 3
    assert request.parallel is True
    assert request.include_domains is None
    assert request.exclude_domains == ["twitter.com", "instagram.com"]
    assert result.diagnostics["engines"] == ["bing", "brave", "google"]


@pytest.mark.asyncio
async def test_single_engine_plan_skips_parallel_fan_out() -> None:
    orchestrator = ParallelOrchestrator()
    await _executor(orchestrator=orchestrator).run(
        "SELECT facts FROM web WHERE topic = 'funding' AND engine = google")
    assert orchestrator.parallel_calls == []
    assert orchestrator.calls


@pytest.mark.asyncio
async def test_search_failure_is_reported_not_raised() -> None:
    result = await _executor(
        orchestrator=FakeOrchestrator(error=RuntimeError("engine down"))
    ).run("SELECT facts FROM web WHERE topic = 'funding'")
    assert result.facts == []
    assert "no_results" in result.gaps
    assert result.diagnostics["search_errors"]
    assert "engine down" in result.diagnostics["search_errors"][0]["message"]


@pytest.mark.asyncio
async def test_disabled_executor_raises() -> None:
    executor = _executor(config=web_query_config(enabled=False))
    with pytest.raises(WebQueryDisabledError):
        await executor.run("SELECT facts FROM web WHERE topic = 'a'")


@pytest.mark.asyncio
async def test_fetch_failure_falls_back_to_snippet_facts() -> None:
    class FailingFetcher:
        async def scrape(self, url: str) -> Dict[str, Any]:
            raise RuntimeError("blocked")

    async def failing_scrape(url: str, client: Any, **kwargs: Any):
        raise RuntimeError("blocked")

    import jiro.query.executor as executor_module

    original = executor_module.scrape_url
    executor_module.scrape_url = failing_scrape
    try:
        result = await _executor(
            config=web_query_config(fetch_top=3),
            fetcher=FailingFetcher(),
        ).run(EXAMPLE_SQL)
    finally:
        executor_module.scrape_url = original
    assert result.facts
    assert all(fact.sources for fact in result.facts)
    assert "fetch_failed" in result.gaps


@pytest.mark.asyncio
async def test_blocked_pages_are_not_used(monkeypatch) -> None:
    async def blocked(url: str, client: Any, **kwargs: Any):
        return {"content": "Access denied. " * 40, "status_code": 403,
                "title": "Denied"}

    monkeypatch.setattr("jiro.query.executor.scrape_url", blocked)
    result = await _executor(
        config=web_query_config(fetch_top=2), fetcher=object(),
    ).run(EXAMPLE_SQL)
    assert result.facts
    assert all("Access denied" not in fact.text for fact in result.facts)
    assert "fetch_failed" in result.gaps


@pytest.mark.asyncio
async def test_result_is_json_serialisable() -> None:
    import json

    result = await _executor().run(EXAMPLE_SQL)
    payload = json.loads(json.dumps(result.to_dict(), default=str))
    assert payload["facts"]
    assert payload["sources"]
    assert isinstance(payload["confidence"], float)
    assert payload["sql"] == EXAMPLE_SQL


# --------------------------------------------------------------- CLI


def test_query_cli_parses_without_network() -> None:
    from typer.testing import CliRunner

    from jiro.cli import app

    result = CliRunner().invoke(
        app, ["query", "parse",
              "SELECT facts FROM web WHERE topic = 'a' LIMIT 5"])
    assert result.exit_code == 0
    assert '"limit": 5' in result.output


def test_query_cli_reports_parse_error() -> None:
    from typer.testing import CliRunner

    from jiro.cli import app

    result = CliRunner().invoke(
        app, ["query", "parse", "SELECT nope FROM web WHERE topic = 'a'"])
    assert result.exit_code == 1
    assert "unknown projection" in result.output


# --------------------------------------------------------------- MCP wiring


def test_mcp_tools_expose_web_query() -> None:
    tool = next(t for t in mcp_tools() if t["name"] == "web_query")
    assert "SELECT" in tool["description"]
    assert tool["inputSchema"]["required"] == ["sql"]
    assert tool["inputSchema"]["properties"]["sql"]["type"] == "string"


def _call(server: JiroMCPServer, name: str, arguments: Dict[str, Any]):
    return server.dispatch({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    })


@pytest.mark.asyncio
async def test_mcp_web_query_returns_structured_result(settings) -> None:
    result = await _executor().run(EXAMPLE_SQL)

    class StubExecutor:
        async def run(self, sql: str) -> WebQueryResult:
            assert sql == EXAMPLE_SQL
            return result

    server = JiroMCPServer(settings)
    server.web_query = StubExecutor()
    response = await _call(server, "web_query", {"sql": EXAMPLE_SQL})
    text = response["result"]["content"][0]["text"]
    summary, body = text.split("---\n\n", 1)
    assert "Facts:" in summary
    payload = __import__("json").loads(body)
    assert payload["facts"]
    assert payload["sources"]
    assert "confidence" in payload


@pytest.mark.asyncio
async def test_mcp_web_query_parse_error_is_helpful(settings) -> None:
    class StubExecutor:
        async def run(self, sql: str) -> WebQueryResult:
            raise WebQueryParseError(
                "unknown projection 'nope'", position=7,
                hint="did you mean 'facts'?", sql=sql)

    server = JiroMCPServer(settings)
    server.web_query = StubExecutor()
    response = await _call(
        server, "web_query", {"sql": "SELECT nope FROM web"})
    error = response["error"]
    assert error["code"] == -32602
    assert "web_query_parse_error" in error["message"]
    assert "did you mean 'facts'?" in error["message"]
    assert error["data"]["details"]["hint"] == "did you mean 'facts'?"
    assert error["data"]["details"]["position"] == 7


@pytest.mark.asyncio
async def test_mcp_web_query_requires_sql(settings) -> None:
    server = JiroMCPServer(settings)
    server.web_query = object()
    response = await _call(server, "web_query", {})
    assert response["error"]["code"] == -32602
    assert "sql" in response["error"]["message"]


@pytest.mark.asyncio
async def test_mcp_web_query_disabled(settings) -> None:
    server = JiroMCPServer(settings)
    server.web_query = None
    response = await _call(
        server, "web_query", {"sql": "SELECT facts FROM web WHERE topic = 'a'"})
    assert response["error"]["code"] == -32603
    assert "disabled" in response["error"]["message"]
