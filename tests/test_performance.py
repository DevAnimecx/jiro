"""T14: latency budgets, concurrency, single-file storage, image shape.

These are regression gates, not marketing numbers. They run offline against
fake engines and a real SQLite database, so a slow cache path or a runaway
fan-out fails CI without touching the network.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any, List

import pytest_asyncio

from jiro.cache import CacheManager
from jiro.config import Settings
from jiro.db import Database
from jiro.models import OrganicResult, SearchRequest, SearchResponse
from jiro.proxy import ProxyManager
from jiro.research.config import ResearchConfig
from jiro.research.fetch import SourceFetcher
from jiro.scraping.engines import SearchOrchestrator

def percentile(values: List[float], pct: float) -> float:
    """Nearest-rank percentile, in milliseconds."""
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = max(0, min(len(ordered) - 1, int(round((pct / 100) * len(ordered) + 0.5)) - 1))
    return ordered[index]


class FakeEngine:
    name = "duckduckgo"
    types = {"web"}
    supports_pagination = False

    def __init__(self, client: Any, settings: Any) -> None:
        self.client = client
        self.settings = settings

    async def search(self, req: SearchRequest) -> SearchResponse:
        await asyncio.sleep(0)
        rows = [
            OrganicResult(
                position=index + 1,
                title=f"{req.q} result {index + 1}",
                link=f"https://result{index + 1}.test/{index + 1}",
                snippet=f"{req.q} snippet {index + 1}",
            )
            for index in range(min(req.num, 3))
        ]
        return SearchResponse(
            search_metadata={"engine": self.name},
            organic_results=rows,
        )


class FakeRegistry:
    def names(self) -> List[str]:
        return [FakeEngine.name]

    def get(self, name: str) -> Any:
        return FakeEngine


def _settings(tmp_path: Path) -> Settings:
    settings = Settings()
    settings.raw["db"]["path"] = str(tmp_path / "jiro.db")
    settings.raw["cache"]["type"] = "sqlite"
    settings.raw["scraping"]["engines"] = ["duckduckgo"]
    settings.raw["scraping"]["fallback_order"] = ["duckduckgo"]
    settings.raw["scraping"]["robots_txt"]["enabled"] = False
    return settings


@pytest_asyncio.fixture
async def db(tmp_path: Path):
    database = Database(str(tmp_path / "jiro.db"))
    await database.connect()
    yield database
    await database.close()


class TestCacheBudget:
    async def test_sqlite_cache_hit_p95_under_50ms(self, db: Database) -> None:
        cache = CacheManager(db, ttl=3600)
        payload = {"answer": "x" * 2048, "rows": list(range(20))}
        for index in range(50):
            await cache.put(f"key-{index}", payload)

        timings: List[float] = []
        for index in range(200):
            started = time.perf_counter()
            hit = await cache.get(f"key-{index % 50}")
            timings.append((time.perf_counter() - started) * 1000)
            assert hit is not None

        assert percentile(timings, 50) < 10.0
        assert percentile(timings, 95) < 50.0

    async def test_orchestrator_cache_hit_p95_under_50ms(self, db: Database) -> None:
        settings = _settings(Path("."))
        cache = CacheManager(db, ttl=3600)
        orchestrator = SearchOrchestrator(settings, client=None, cache=cache)
        orchestrator.registry = FakeRegistry()
        request = SearchRequest(q="cache budget query", num=3, engine="duckduckgo")

        first = await orchestrator.search(request)
        assert first.search_metadata.get("cached") is not True

        timings: List[float] = []
        for _ in range(100):
            started = time.perf_counter()
            hit = await orchestrator.search(request)
            timings.append((time.perf_counter() - started) * 1000)
            assert hit.search_metadata["cached"] is True

        assert percentile(timings, 95) < 50.0


class TestConcurrency:
    async def test_100_concurrent_requests_p99_under_10s(self, db: Database) -> None:
        settings = _settings(Path("."))
        cache = CacheManager(db, ttl=3600)
        orchestrator = SearchOrchestrator(settings, client=None, cache=cache)
        orchestrator.registry = FakeRegistry()

        async def one(index: int) -> float:
            started = time.perf_counter()
            response = await orchestrator.search(
                SearchRequest(q=f"concurrent query {index}", num=3, engine="duckduckgo"))
            elapsed = (time.perf_counter() - started) * 1000
            assert response.organic_results
            return elapsed

        results = await asyncio.gather(
            *[one(index) for index in range(100)], return_exceptions=True)
        errors = [item for item in results if isinstance(item, BaseException)]
        assert not errors, errors[:3]
        timings = [float(item) for item in results if not isinstance(item, BaseException)]

        assert len(timings) == 100
        assert percentile(timings, 99) < 10_000.0
        stats = await cache.stats()
        assert stats["backend"] == "sqlite"


class TestFetchBudget:
    async def test_20_pages_p95_under_2s(self, tmp_path: Path) -> None:
        class Scraper:
            async def get(self, url: str, *, engine: str = "scrape"):
                html = (
                    "<html><head><title>Page</title></head><body>"
                    "<p>Acme pricing starts at $20 per month.</p></body></html>"
                )
                return html, type("R", (), {"url": url})()

        settings = _settings(tmp_path)
        fetcher = SourceFetcher(
            ResearchConfig.from_settings(settings), Scraper(), allow_private=True)
        timings: List[float] = []
        for index in range(20):
            started = time.perf_counter()
            outcome = await fetcher.fetch(f"http://page{index}.test/pricing")
            timings.append((time.perf_counter() - started) * 1000)
            assert outcome.ok and "Acme pricing" in outcome.text

        assert percentile(timings, 95) < 2_000.0


class TestProxy:
    def test_list_file_is_loaded_and_deduplicated(self, tmp_path: Path) -> None:
        settings = Settings()
        settings.raw["scraping"]["proxy"]["enabled"] = True
        settings.raw["scraping"]["proxy"]["url"] = "http://one.test:8080"
        listing = tmp_path / "proxies.txt"
        listing.write_text(
            "# curated list\nhttp://two.test:8080\n\nhttp://one.test:8080\n",
            encoding="utf-8",
        )
        settings.raw["scraping"]["proxy"]["list_file"] = str(listing)

        manager = ProxyManager(settings)
        assert manager.configured_urls() == [
            "http://one.test:8080", "http://two.test:8080"]

    def test_circuit_opens_after_threshold_and_recovers(self) -> None:
        settings = Settings()
        settings.raw["scraping"]["proxy"]["enabled"] = True
        settings.raw["scraping"]["proxy"]["url"] = "http://one.test:8080,http://two.test:8080"
        settings.raw["scraping"]["proxy"]["failure_threshold"] = 2
        manager = ProxyManager(settings)

        manager.record_failure("http://one.test:8080")
        assert "http://one.test:8080" in manager.healthy_urls()
        manager.record_failure("http://one.test:8080")
        assert "http://one.test:8080" not in manager.healthy_urls()
        assert manager.info()["cooling_down"] == ["http://one.test:8080"]

        manager.record_success("http://one.test:8080")
        assert "http://one.test:8080" in manager.healthy_urls()

    async def test_health_check_updates_state(self, monkeypatch) -> None:
        import httpx

        settings = Settings()
        settings.raw["scraping"]["proxy"]["enabled"] = True
        settings.raw["scraping"]["proxy"]["url"] = "http://one.test:8080"
        manager = ProxyManager(settings)

        class Response:
            status_code = 200

        class Client:
            def __init__(self, **kwargs: Any) -> None:
                self.kwargs = kwargs

            async def __aenter__(self) -> "Client":
                return self

            async def __aexit__(self, *args: Any) -> bool:
                return False

            async def get(self, url: str) -> Response:
                return Response()

        monkeypatch.setattr(httpx, "AsyncClient", Client)
        result = await manager.check_health()
        assert result["http://one.test:8080"]["ok"] is True
        assert manager.info()["healthy"] == 1


class TestPackaging:
    def test_no_redis_or_postgres_runtime(self) -> None:
        root = Path(__file__).resolve().parents[1]
        assert not (root / "jiro" / "redis_cache.py").exists()
        assert not (root / "jiro" / "cache_advanced.py").exists()
        pyproject = (root / "pyproject.toml").read_text(encoding="utf-8").lower()
        assert "redis" not in pyproject
        assert "postgres" not in pyproject

    def test_dockerfile_is_alpine_without_a_browser(self) -> None:
        root = Path(__file__).resolve().parents[1]
        text = (root / "Dockerfile").read_text(encoding="utf-8").lower()
        instructions = "\n".join(
            line for line in text.splitlines() if not line.strip().startswith("#"))
        assert "python:3.11-alpine" in instructions
        assert "apk add" in instructions
        assert "chromium" not in instructions
        assert "playwright" not in instructions
        assert "camoufox" not in instructions
        assert "user jiro" in instructions
        assert (root / "scripts" / "check_image_size.py").exists()
