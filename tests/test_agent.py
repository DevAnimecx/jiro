"""T13: ``jiro agent`` end-to-end, offline, with real memory and trust."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest
import pytest_asyncio

from jiro.agent.extract import (
    attributes_from_question,
    count_from_question,
    entity_candidates,
    find_value,
    quoted_entities,
    subject_from_question,
    value_key,
)
from jiro.agent.pipeline import AgentError, ResearchAgent
from jiro.agent.planner import build_plan, build_queries, parse_json
from jiro.agent.render import render_markdown, slugify, write_report
from jiro.agent.types import Cell, Report, Source
from jiro.config import Settings
from jiro.db import Database
from jiro.memory.config import MemoryConfig
from jiro.memory.service import MemoryService
from jiro.memory.sqlite_repo import SqlMemoryRepository
from jiro.memory.types import MemoryType
from jiro.models import OrganicResult, SearchResponse
from jiro.research.config import ResearchConfig
from jiro.research.fetch import SourceFetcher
from jiro.trust.graph import TrustEngine

QUESTION = (
    "Research the top 2 competitors to JiroSearch. "
    "For each: pricing, features, GitHub stars, last update. "
    "Cite all sources."
)

PAGES: Dict[str, str] = {
    "https://alpha-one.test/acme": """
        <html><head><title>Acme pricing and features</title></head><body>
        <p>Acme pricing starts at $20 per month for the starter plan.</p>
        <p>Acme features include hybrid search and page scraping.</p>
        <p>Acme has 1,200 GitHub stars and ships weekly.</p>
        <p>Acme was last updated in March 2026.</p>
        </body></html>
    """,
    "https://alpha-two.test/acme": """
        <html><head><title>Acme review</title></head><body>
        <p>Acme pricing starts at $20 per month for the starter plan.</p>
        <p>Acme features include hybrid search and page scraping.</p>
        <p>Acme has 1,200 GitHub stars and ships weekly.</p>
        <p>Acme was last updated in March 2026.</p>
        </body></html>
    """,
    "https://beta-one.test/beta": """
        <html><head><title>Beta API</title></head><body>
        <p>Beta pricing is free for the first 1,000 calls.</p>
        <p>Beta features cover social search and monitoring.</p>
        <p>Beta has 4,500 GitHub stars on its main repository.</p>
        <p>Beta was last updated in January 2026.</p>
        </body></html>
    """,
    "https://beta-two.test/beta": """
        <html><head><title>Beta changelog</title></head><body>
        <p>Beta pricing is free for the first 1,000 calls.</p>
        <p>Beta features cover social search and monitoring.</p>
        <p>Beta has 4,500 GitHub stars on its main repository.</p>
        <p>Beta was last updated in January 2026.</p>
        </body></html>
    """,
}

DISCOVERY = [
    ("Acme - AI search platform", "https://alpha-one.test/acme",
     "Acme is an AI search platform."),
    ("Beta | Search API", "https://beta-one.test/beta",
     "Beta is a search API."),
    ("JiroSearch - self-hosted search", "https://jiro.example/home",
     "JiroSearch is self-hosted."),
    ("Best AI search tools 2026", "https://listicle.test/best",
     "A list of tools."),
]

ENTITY_RESULTS = {
    "acme": [
        ("Acme pricing and features", "https://alpha-one.test/acme",
         "Acme pricing starts at $20 per month."),
        ("Acme review", "https://alpha-two.test/acme",
         "Acme has 1,200 GitHub stars."),
    ],
    "beta": [
        ("Beta API", "https://beta-one.test/beta",
         "Beta pricing is free for the first 1,000 calls."),
        ("Beta changelog", "https://beta-two.test/beta",
         "Beta has 4,500 GitHub stars."),
    ],
}


class FakeOrchestrator:
    def __init__(self) -> None:
        self.calls: List[str] = []

    async def search(self, request: Any) -> SearchResponse:
        query = request.q
        self.calls.append(query)
        lower = query.lower()
        if "acme" in lower:
            rows = ENTITY_RESULTS["acme"]
        elif "beta" in lower:
            rows = ENTITY_RESULTS["beta"]
        else:
            rows = DISCOVERY
        return SearchResponse(
            search_metadata={"engine": "fake"},
            organic_results=[
                OrganicResult(position=index + 1, title=title, link=url,
                              snippet=snippet)
                for index, (title, url, snippet) in enumerate(rows)
            ],
        )


class FakeResponse:
    def __init__(self, url: str) -> None:
        self.url = url
        self.headers = {"content-type": "text/html; charset=utf-8"}


class FakeScraper:
    def __init__(self) -> None:
        self.calls: List[str] = []

    async def get(self, url: str, *, engine: str = "scrape"):
        self.calls.append(url)
        html = PAGES.get(url)
        if html is None:
            html = ("<html><body><p>Nothing useful was published on this "
                    "page.</p></body></html>")
        return html, FakeResponse(url)


@pytest_asyncio.fixture
async def service(db: Database):
    config = MemoryConfig.from_settings(Settings())
    memory = MemoryService(SqlMemoryRepository(db), config)
    await memory.initialize()
    return memory


def _build_agent(settings, db, service, *, trust=None, out_dir=None):
    orchestrator = FakeOrchestrator()
    scraper = FakeScraper()
    fetcher = SourceFetcher(
        ResearchConfig.from_settings(settings), scraper, allow_private=True)
    agent = ResearchAgent(
        settings,
        orchestrator=orchestrator,
        fetcher=fetcher,
        llm=None,
        memory=service,
        trust=trust if trust is not None else TrustEngine(db),
        out_dir=out_dir or Path.cwd() / "jiro_research",
        engine="auto",
    )
    return agent, orchestrator, scraper


class TestQuestionParsing:
    def test_attributes_come_from_for_each(self) -> None:
        assert attributes_from_question(QUESTION) == [
            "pricing", "features", "GitHub stars", "last update"]

    def test_output_instructions_are_not_attributes(self) -> None:
        question = "Compare A and B. For each: price, output as a table."
        assert attributes_from_question(question) == ["price"]

    def test_no_attributes_returns_empty(self) -> None:
        assert attributes_from_question("What is Jiro?") == []

    def test_count_is_clamped(self) -> None:
        assert count_from_question("top 7 competitors", maximum=5) == 5
        assert count_from_question("top three tools") == 3
        assert count_from_question("no number") == 5

    def test_quoted_entities(self) -> None:
        names = quoted_entities('Compare "Acme" with "Beta" and "Acme"')
        assert names == ["Acme", "Beta"]

    def test_subject_from_question(self) -> None:
        assert subject_from_question(QUESTION) == "JiroSearch"

    def test_candidates_skip_listicles_and_subject(self) -> None:
        results = [
            {"title": "Acme - AI search", "url": "https://a.test/1"},
            {"title": "Best AI search tools", "url": "https://b.test/2"},
            {"title": "JiroSearch - self-hosted", "url": "https://c.test/3"},
            {"title": "Beta | Search API", "url": "https://d.test/4"},
        ]
        names = entity_candidates(results, limit=5, subject="JiroSearch")
        assert names == ["Acme", "Beta"]

    def test_find_value_picks_a_quote(self) -> None:
        text = ("Acme pricing starts at $20 per month. "
                "Acme was founded in 2020.")
        value = find_value(text, "pricing", "Acme")
        assert value.startswith("Acme pricing starts at $20")

    def test_find_value_ignores_boilerplate(self) -> None:
        text = "Accept all cookies to continue. Acme pricing is $20 per month."
        assert find_value(text, "pricing", "Acme").startswith("Acme pricing")

    def test_value_key_normalises(self) -> None:
        assert value_key("$20 per month") == value_key("$20  Per Month!")


class TestPlanner:
    async def test_quoted_entities_skip_discovery(self) -> None:
        plan = await build_plan(
            'Compare "Acme" and "Beta". For each: pricing',
            candidates=[], llm=None)
        assert plan.entities == ["Acme", "Beta"]
        assert plan.origin == "question"
        assert plan.queries[0][1].startswith("Acme pricing")

    async def test_search_candidates_are_used_without_llm(self) -> None:
        plan = await build_plan(
            QUESTION,
            candidates=[{"title": "Acme - AI search", "url": "https://a.test"},
                        {"title": "Beta | API", "url": "https://b.test"}],
            llm=None, limit=5, subject="JiroSearch")
        assert plan.entities == ["Acme", "Beta"]
        assert plan.origin == "search"

    def test_queries_carry_attributes(self) -> None:
        queries = build_queries(["Acme"], ["pricing", "features"])
        assert queries == [("Acme", "Acme pricing features")]

    def test_parse_json_tolerates_fences(self) -> None:
        assert parse_json('```json\n{"entities": ["A"]}\n```') == {
            "entities": ["A"]}


class TestEndToEnd:
    async def test_run_produces_cited_table(
        self, settings: Settings, db: Database, service, tmp_path
    ) -> None:
        agent, orchestrator, scraper = _build_agent(
            settings, db, service, out_dir=tmp_path / "out")
        report = await agent.research(
            QUESTION, max_entities=2, results_per_entity=2, fetch_top=1)

        assert report.entities == ["Acme", "Beta"]
        assert report.attributes == [
            "pricing", "features", "GitHub stars", "last update"]
        assert len(report.cells) == 8
        assert all(cell.filled for cell in report.cells)
        assert all(cell.sources for cell in report.cells)
        assert "pricing starts at $20" in report.cell(
            "Acme", "pricing").value
        assert "GitHub stars" in report.cell("Acme", "GitHub stars").value
        assert "[1]" in report.answer
        assert scraper.calls, "the pipeline must read pages, not just snippets"
        assert len(orchestrator.calls) == 3  # discovery + one per entity

        cited = report.cited_sources()
        assert len(cited) >= 4
        assert all(source.url.startswith("https://") for source in cited)
        assert {source.id for source in cited} <= {
            source.id for source in report.sources}

    async def test_report_is_saved_as_markdown_and_json(
        self, settings: Settings, db: Database, service, tmp_path
    ) -> None:
        out = tmp_path / "out"
        agent, _, _ = _build_agent(settings, db, service, out_dir=out)
        report = await agent.research(
            QUESTION, max_entities=2, results_per_entity=2, fetch_top=1)

        markdown = Path(report.artifacts["markdown"])
        payload_path = Path(report.artifacts["json"])
        assert markdown.exists() and payload_path.exists()
        text = markdown.read_text(encoding="utf-8")
        assert "| Entity | pricing | features |" in text
        assert "## Sources" in text
        assert "https://alpha-one.test/acme" in text

        payload = json.loads(payload_path.read_text(encoding="utf-8"))
        assert payload["schema_version"] == 1
        assert payload["question"] == QUESTION
        assert len(payload["rows"]) == 2
        assert payload["sources"][0]["url"]
        assert payload["artifacts"]["json"] == str(payload_path)
        assert payload["elapsed_ms"] >= 0

    async def test_memory_makes_the_second_run_instant(
        self, settings: Settings, db: Database, service, tmp_path
    ) -> None:
        agent, orchestrator, scraper = _build_agent(
            settings, db, service, out_dir=tmp_path / "out")
        first = await agent.research(
            QUESTION, max_entities=2, results_per_entity=2, fetch_top=1)
        assert first.memory_id
        called = len(orchestrator.calls)
        fetched = len(scraper.calls)

        second = await agent.research(
            QUESTION, max_entities=2, results_per_entity=2, fetch_top=1)
        assert second.cached is True
        assert second.answer == first.answer
        assert second.memory_id == first.memory_id
        assert len(orchestrator.calls) == called
        assert len(scraper.calls) == fetched
        assert second.elapsed_ms < 2000

        events = await service.retrieve(
            QUESTION, types=(MemoryType.EPISODIC,), limit=10)
        assert any(str(hit.record.content.get("event", "")).startswith(
            "jiro agent:") for hit in events)

    async def test_semantic_facts_are_stored(
        self, settings: Settings, db: Database, service, tmp_path
    ) -> None:
        agent, _, _ = _build_agent(
            settings, db, service, out_dir=tmp_path / "out")
        report = await agent.research(
            QUESTION, max_entities=2, results_per_entity=2, fetch_top=1)
        assert report.memory_id

        hits = await service.retrieve(
            "Acme pricing", types=(MemoryType.SEMANTIC,), limit=10)
        assert hits, "extracted cells must become semantic facts"
        assert any(hit.record.content.get("subject") == "Acme" for hit in hits)

    async def test_trust_scores_are_updated(
        self, settings: Settings, db: Database, service, tmp_path
    ) -> None:
        trust = TrustEngine(db)
        agent, _, _ = _build_agent(
            settings, db, service, trust=trust, out_dir=tmp_path / "out")
        report = await agent.research(
            QUESTION, max_entities=2, results_per_entity=2, fetch_top=1)

        assert report.trust_updated, "corroborated cells must move trust"
        score = await trust.get("alpha-one.test")
        assert score.interactions > 0

    async def test_cached_run_is_skipped_with_fresh(
        self, settings: Settings, db: Database, service, tmp_path
    ) -> None:
        agent, orchestrator, _ = _build_agent(
            settings, db, service, out_dir=tmp_path / "out")
        await agent.research(
            QUESTION, max_entities=2, results_per_entity=2, fetch_top=1)
        called = len(orchestrator.calls)
        fresh = await agent.research(
            QUESTION, max_entities=2, results_per_entity=2, fetch_top=1,
            fresh=True)
        assert fresh.cached is False
        assert len(orchestrator.calls) > called

    async def test_missing_artifact_forces_a_new_run(
        self, settings: Settings, db: Database, service, tmp_path
    ) -> None:
        agent, orchestrator, _ = _build_agent(
            settings, db, service, out_dir=tmp_path / "out")
        first = await agent.research(
            QUESTION, max_entities=2, results_per_entity=2, fetch_top=1)
        Path(first.artifacts["json"]).unlink()
        called = len(orchestrator.calls)
        second = await agent.research(
            QUESTION, max_entities=2, results_per_entity=2, fetch_top=1)
        assert second.cached is False
        assert len(orchestrator.calls) > called

    async def test_empty_question_is_refused(
        self, settings: Settings, db: Database, service
    ) -> None:
        agent, _, _ = _build_agent(settings, db, service)
        with pytest.raises(AgentError, match="question"):
            await agent.research("   ")

    async def test_no_entities_is_refused(
        self, settings: Settings, db: Database, service, tmp_path
    ) -> None:
        class Empty:
            async def search(self, request):
                return SearchResponse(search_metadata={"engine": "fake"})

        agent = ResearchAgent(
            settings, orchestrator=Empty(), fetcher=None, llm=None,
            memory=service, trust=None, out_dir=tmp_path / "out")
        with pytest.raises(AgentError, match="no entities"):
            await agent.research("compare things", max_entities=2)


class TestOutput:
    def test_slug_is_stable_and_readable(self) -> None:
        slug = slugify(QUESTION)
        assert slug.startswith("research-the-top-2-competitors")
        assert slug == slugify(QUESTION)
        assert slug != slugify(QUESTION + "!")

    def test_markdown_escapes_pipes(self) -> None:
        report = Report(
            question="Q", entities=["A"], attributes=["pricing"],
            sources=[Source(id=1, url="https://a.test", title="A",
                            domain="a.test")],
            cells=[Cell(entity="A", attribute="pricing",
                        value="a | b", confidence=0.8, sources=[1])],
        )
        assert "a \\| b" in render_markdown(report)

    def test_citations_resolve_to_sources(self) -> None:
        sources = [
            Source(id=index, url=f"https://s{index}.test", domain=f"s{index}.test")
            for index in range(1, 13)
        ]
        report = Report(
            question="Q", entities=["A"], attributes=["x"],
            sources=sources,
            cells=[Cell(entity="A", attribute="x", value="v",
                        confidence=0.8, sources=list(range(1, 11))),
                   Cell(entity="A", attribute="x2", value="v",
                        confidence=0.8, sources=[11, 12])],
        )
        assert len(report.cited_sources()) == 12
        markdown = render_markdown(report)
        assert markdown.count("https://s") >= 12

    def test_write_report_returns_absolute_paths(self, tmp_path) -> None:
        report = Report(question="Q", entities=["A"], attributes=["x"])
        paths = write_report(report, tmp_path / "reports")
        assert Path(paths["json"]).is_absolute()
        assert Path(paths["markdown"]).read_text(encoding="utf-8").startswith("# Q")
