"""T4 "Nexus" memory tests: trust, temporal, dream, engines, vectors, API.

These tests use the real SQLite schema and the real memory stack. The only
substitutions are the LLM (a stub, because tests must never call a model) and
the HTTP transport (ASGI in-process, because there is no server to start).
"""

from __future__ import annotations

import calendar
import time
from types import SimpleNamespace
from typing import Any, Dict, Optional

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from starlette.responses import JSONResponse

from jiro.auth import AuthContext
from jiro.db import Database
from jiro.errors import JiroError
from jiro.memory import (
    MemoryScope,
    MemoryService,
    MemoryStatus,
    MemoryType,
    ScopeKind,
    SqlMemoryRepository,
    Verification,
)
from jiro.memory.api import router as memory_router
from jiro.memory.app import build_memory_service
from jiro.memory.config import MemoryConfig
from jiro.memory.dream import Dreamer
from jiro.memory.embeddings import (
    HashingEmbeddingProvider,
    OnnxEmbeddingProvider,
    build_adapter,
)
from jiro.memory.episodic import InteractionRecorder
from jiro.memory.errors import MemoryProviderError, MemoryValidationError
from jiro.memory.hooks import record_scrape as hook_scrape
from jiro.memory.hooks import record_search as hook_search
from jiro.memory.procedural import EngineTracker, query_pattern
from jiro.memory.semantic import LLMFactExtractor, extract_facts, ingest_facts
from jiro.memory.store import MemoryVectorIndex
from jiro.memory.temporal import (
    TemporalIndex,
    normalise_url,
    parse_since,
)
from jiro.memory.trust import TrustStore, normalise_domain
from jiro.memory.types import Provenance
from jiro.server.deps import get_auth_context

from tests.conftest_memory import (  # noqa: F401  (fixture re-export)
    memory_config,
    memory_db,
    memory_repo,
    memory_service,
    make_memory_settings,
)

OWNER = "key_a"
OTHER = "key_b"


def global_scope(owner: Optional[str] = OWNER) -> MemoryScope:
    return MemoryScope(kind=ScopeKind.GLOBAL, owner_key_id=owner)


# ====================================================================== trust
class TestDomainNormalisation:
    def test_lowercases_and_strips_www_and_default_port(self):
        assert normalise_domain("https://www.Example.COM:443/a/b") == "example.com"

    def test_keeps_registrable_host_for_multi_label_suffix(self):
        assert normalise_domain("news.example.co.uk") == "example.co.uk"
        assert normalise_domain("api.shop.example.com") == "example.com"

    def test_localhost_is_accepted(self):
        assert normalise_domain("localhost:8080") == "localhost"

    def test_empty_domain_is_rejected(self):
        with pytest.raises(MemoryValidationError):
            normalise_domain("   ")

    def test_hostless_string_is_rejected(self):
        with pytest.raises(MemoryValidationError):
            normalise_domain("not a domain")


class TestTrustStore:
    async def test_unknown_domain_returns_the_prior(self, memory_db):
        store = TrustStore(memory_db, prior_alpha=2.0, prior_beta=2.0)
        score = await store.get("unknown.example")
        assert score.known is False
        assert score.score == pytest.approx(0.5)
        assert score.interactions == 0

    async def test_good_interaction_moves_the_posterior(self, memory_db):
        store = TrustStore(memory_db, prior_alpha=2.0, prior_beta=2.0)
        score = await store.record("example.com", outcome="good")
        assert score.domain == "example.com"
        assert score.alpha == pytest.approx(3.0)
        assert score.beta == pytest.approx(2.0)
        assert score.score == pytest.approx(0.6)
        assert score.interactions == 1

    async def test_bad_interaction_moves_it_the_other_way(self, memory_db):
        store = TrustStore(memory_db, prior_alpha=2.0, prior_beta=2.0)
        score = await store.record("example.com", outcome="bad")
        assert score.alpha == pytest.approx(2.0)
        assert score.beta == pytest.approx(3.0)
        assert score.score == pytest.approx(0.4)

    async def test_verification_counts_as_extra_evidence(self, memory_db):
        store = TrustStore(memory_db, prior_alpha=2.0, prior_beta=2.0)
        score = await store.record("example.com", outcome="good", verified=True)
        assert score.alpha == pytest.approx(3.5)
        assert score.verified == 1

    async def test_components_are_clamped_and_ewma_smoothed(self, memory_db):
        store = TrustStore(memory_db, prior_alpha=2.0, prior_beta=2.0)
        score = await store.record(
            "example.com", outcome="good", accuracy=2.0, freshness=-1.0)
        assert score.components["accuracy"] == pytest.approx(0.65)
        assert score.components["freshness"] == pytest.approx(0.35)

    async def test_invalid_outcome_is_rejected(self, memory_db):
        store = TrustStore(memory_db)
        with pytest.raises(MemoryValidationError):
            await store.record("example.com", outcome="excellent")

    async def test_owner_isolation(self, memory_db):
        store = TrustStore(memory_db)
        await store.record("example.com", outcome="good", owner_key_id=OWNER)
        mine = await store.get("example.com", owner_key_id=OWNER)
        theirs = await store.get("example.com", owner_key_id=OTHER)
        assert mine.known is True
        assert theirs.known is False

    async def test_top_and_distribution(self, memory_db):
        store = TrustStore(memory_db)
        for _ in range(3):
            await store.record("good.example", outcome="good")
        for _ in range(2):
            await store.record("bad.example", outcome="bad")
        top = await store.top()
        assert [score.domain for score in top] == [
            "good.example", "bad.example"]
        distribution = await store.distribution()
        assert sum(distribution.values()) == 2

    async def test_forget_removes_only_that_owner(self, memory_db):
        store = TrustStore(memory_db)
        await store.record("example.com", owner_key_id=OWNER)
        await store.record("example.com", owner_key_id=OTHER)
        removed = await store.forget(owner_key_id=OWNER)
        assert removed == 1
        assert (await store.get("example.com", owner_key_id=OWNER)).known is False
        assert (await store.get("example.com", owner_key_id=OTHER)).known is True


# =================================================================== temporal
class TestUrlNormalisation:
    def test_canonical_form(self):
        assert normalise_url(
            "HTTPS://Example.COM:443/a/b?x=1#frag"
        ) == "https://example.com/a/b?x=1"

    def test_root_path_is_added(self):
        assert normalise_url("https://example.com") == "https://example.com/"

    def test_non_http_scheme_is_rejected(self):
        with pytest.raises(MemoryValidationError):
            normalise_url("ftp://example.com/file")


class TestParseSince:
    def test_relative_window(self):
        now = 1_800_000_000.0
        assert parse_since("7d", now=now) == now - 7 * 86400
        assert parse_since("2h", now=now) == now - 2 * 3600

    def test_default_is_one_week(self):
        now = 1_800_000_000.0
        assert parse_since(None, now=now) == now - 7 * 86400

    def test_iso_date_is_utc(self):
        now = 1_800_000_000.0
        expected = calendar.timegm(time.strptime("2026-11-01", "%Y-%m-%d"))
        assert parse_since("2026-11-01", now=now) == expected

    def test_garbage_is_rejected(self):
        with pytest.raises(MemoryValidationError):
            parse_since("last tuesday")


class TestTemporalIndex:
    async def test_unchanged_content_adds_no_row(self, memory_db):
        index = TemporalIndex(memory_db)
        first, created = await index.record("https://example.com/page", "hello")
        second, created_again = await index.record(
            "https://example.com/page", "hello")
        assert created is True
        assert created_again is False
        assert second.id == first.id
        assert await index.count() == 1

    async def test_changed_content_adds_exactly_one_row(self, memory_db):
        index = TemporalIndex(memory_db)
        await index.record("https://example.com/page", "version one")
        await index.record("https://example.com/page", "version two")
        assert await index.count() == 2
        latest = await index.latest("https://example.com/page")
        assert latest is not None and "two" in latest.content_text

    async def test_a_revert_is_a_new_version(self, memory_db):
        index = TemporalIndex(memory_db)
        await index.record("https://example.com/page", "A")
        await index.record("https://example.com/page", "B")
        await index.record("https://example.com/page", "A")
        assert await index.count() == 3
        timeline = await index.timeline("https://example.com/page")
        assert [snap.content_text for snap in timeline] == ["A", "B", "A"]

    async def test_line_ending_only_change_is_not_a_new_version(self, memory_db):
        index = TemporalIndex(memory_db)
        await index.record("https://example.com/page", "a\nb\n")
        await index.record("https://example.com/page", "a\r\nb\r\n")
        assert await index.count() == 1

    async def test_timeline_is_newest_first(self, memory_db):
        index = TemporalIndex(memory_db)
        now = time.time()
        await index.record(
            "https://example.com/page", "old", fetched_at=now - 100)
        await index.record(
            "https://example.com/page", "new", fetched_at=now)
        timeline = await index.timeline("https://example.com/page")
        assert [snap.content_text for snap in timeline] == ["new", "old"]

    async def test_diff_reports_added_and_removed_lines(self, memory_db):
        index = TemporalIndex(memory_db)
        now = time.time()
        await index.record(
            "https://example.com/page", "Alpha\nBeta",
            fetched_at=now - 10 * 86400)
        await index.record(
            "https://example.com/page", "Alpha\nGamma",
            fetched_at=now)
        diff = await index.diff("https://example.com/page", since="5d")
        assert diff.changed is True
        assert diff.added_lines == ["Gamma"]
        assert diff.removed_lines == ["Beta"]
        assert diff.similarity is not None and diff.similarity < 1.0

    async def test_diff_without_a_baseline_is_explicit(self, memory_db):
        index = TemporalIndex(memory_db)
        await index.record("https://example.com/page", "only version")
        diff = await index.diff("https://example.com/page", since="5d")
        assert diff.changed is False
        assert "no snapshot" in diff.reason

    async def test_snapshot_body_is_truncated(self, memory_db):
        index = TemporalIndex(memory_db, max_content_chars=1000)
        snapshot, _ = await index.record(
            "https://example.com/big", "x" * 5000)
        assert len(snapshot.content_text) == 1000

    async def test_owner_isolation(self, memory_db):
        index = TemporalIndex(memory_db)
        await index.record(
            "https://example.com/page", "mine", owner_key_id=OWNER)
        assert await index.count(owner_key_id=OWNER) == 1
        assert await index.count(owner_key_id=OTHER) == 0
        assert await index.latest(
            "https://example.com/page", owner_key_id=OTHER) is None

    async def test_forget_url_and_retention(self, memory_db):
        index = TemporalIndex(memory_db)
        now = time.time()
        await index.record(
            "https://example.com/old", "old", fetched_at=now - 40 * 86400)
        await index.record("https://example.com/new", "new", fetched_at=now)
        assert await index.forget(
            owner_key_id=None, url="https://example.com/new") == 1
        assert await index.count() == 1
        assert await index.purge_retention(retention_days=30) == 1
        assert await index.count() == 0

    async def test_urls_aggregates_versions(self, memory_db):
        index = TemporalIndex(memory_db)
        await index.record("https://example.com/a", "one")
        await index.record("https://example.com/a", "two")
        await index.record("https://example.com/b", "one")
        urls = await index.urls()
        by_url = {item["url"]: item["versions"] for item in urls}
        assert by_url["https://example.com/a"] == 2
        assert by_url["https://example.com/b"] == 1


# ==================================================================== engines
class TestEngineTracker:
    async def test_pattern_is_deterministic_and_bounded(self):
        assert query_pattern("python async http client") == (
            "python async http client")
        assert query_pattern("Python async http client") == (
            "python async http client")
        assert query_pattern("") == "*"
        assert len(query_pattern("a b c d e f g").split()) <= 4

    async def test_recommendation_needs_enough_evidence(self, memory_db):
        tracker = EngineTracker(memory_db, min_attempts=3)
        for _ in range(2):
            await tracker.record(pattern="p", engine="google", success=True)
        assert await tracker.recommend("p") is None

        await tracker.record(pattern="p", engine="google", success=True)
        recommendation = await tracker.recommend("p")
        assert recommendation is not None
        assert recommendation.engine == "google"
        assert recommendation.attempts == 3
        assert recommendation.confidence == "medium"

    async def test_laplace_smoothing_beats_a_lucky_single_run(self, memory_db):
        tracker = EngineTracker(memory_db, min_attempts=1)
        await tracker.record(pattern="p", engine="lucky", success=True)
        for _ in range(14):
            await tracker.record(pattern="p", engine="solid", success=True)
        await tracker.record(pattern="p", engine="solid", success=False)
        recommendation = await tracker.recommend("p")
        assert recommendation is not None
        assert recommendation.engine == "solid"

    async def test_stats_are_owner_scoped(self, memory_db):
        tracker = EngineTracker(memory_db)
        await tracker.record(
            pattern="p", engine="google", success=True, owner_key_id=OWNER)
        assert len(await tracker.stats("p", owner_key_id=OWNER)) == 1
        assert await tracker.stats("p", owner_key_id=OTHER) == []

    async def test_forget(self, memory_db):
        tracker = EngineTracker(memory_db)
        await tracker.record(pattern="p", engine="google", success=True)
        assert await tracker.forget() == 1
        assert await tracker.stats("p") == []


# =================================================================== semantic
class TestFactExtraction:
    def test_extracts_documented_claim_shapes(self):
        facts = extract_facts(
            "Acme was founded in 2010. Widget Pro costs $49 per month. "
            "Jiro is a search engine. Acme is based in Berlin."
        )
        by_predicate = {fact.predicate: fact for fact in facts}
        assert by_predicate["founded_in"].object == "2010"
        assert by_predicate["price"].object == "$49 per month"
        assert by_predicate["is_a"].object == "search engine"
        assert by_predicate["based_in"].object == "Berlin"

    def test_pronoun_subjects_are_not_extracted(self):
        assert extract_facts("It was founded in 2010.") == []

    def test_duplicate_sentences_yield_one_fact(self):
        facts = extract_facts(
            "Acme was founded in 2010. Acme was founded in 2010.")
        assert len(facts) == 1

    def test_no_claims_yields_nothing(self):
        assert extract_facts("The weather is nice today.") == []


class _UnavailableLLM:
    available = False


class _JSONLLM:
    available = True

    def __init__(self, answer: str) -> None:
        self.answer = answer

    async def complete(self, messages, system=None):
        return self.answer


class TestLLMExtractor:
    async def test_falls_back_when_no_model_is_configured(self):
        extractor = LLMFactExtractor(_UnavailableLLM())
        facts = await extractor.extract("Acme was founded in 2010.")
        assert len(facts) == 1
        assert facts[0].predicate == "founded_in"

    async def test_uses_the_configured_model_when_available(self):
        extractor = LLMFactExtractor(_JSONLLM(
            '[{"subject":"Jiro","predicate":"is_a","object":"search engine",'
            '"confidence":0.91}]'
        ))
        facts = await extractor.extract("ignored")
        assert len(facts) == 1
        assert facts[0].subject == "Jiro"
        assert facts[0].confidence == pytest.approx(0.91)

    async def test_malformed_model_output_falls_back(self):
        extractor = LLMFactExtractor(_JSONLLM("not json"))
        facts = await extractor.extract("Acme was founded in 2010.")
        assert len(facts) == 1


class TestFactIngestion:
    async def test_facts_are_stored_with_provenance(self, memory_service):
        facts = extract_facts("Acme was founded in 2010.")
        results = await ingest_facts(
            memory_service, facts, scope=global_scope(),
            source_url="https://example.com/acme",
            source_kind="url", source_id="https://example.com/acme",
        )
        assert results[0]["stored"] is True
        record = await memory_service.repo.get(
            results[0]["memory_id"], owner_key_id=OWNER)
        assert record is not None
        provenance = await memory_service.repo.provenance_for(record.id)
        assert provenance and provenance[0].source_id == (
            "https://example.com/acme")

    async def test_a_contradiction_is_reported_not_resolved(
        self, memory_service
    ):
        await ingest_facts(
            memory_service, extract_facts("Acme was founded in 2010."),
            scope=global_scope(), source_url="https://a.example",
            source_id="https://a.example",
        )
        results = await ingest_facts(
            memory_service, extract_facts("Acme was founded in 2015."),
            scope=global_scope(), source_url="https://b.example",
            source_id="https://b.example",
        )
        assert results[0]["stored"] is True
        assert results[0]["contradictions"], "conflict was silently ignored"


# ====================================================================== dream
class TestDreamer:
    async def _episode(self, service, text: str, *, owner: str = OWNER,
                       event: str = "scrape.completed", title: str = "same"):
        record, _ = await service.record_episode(
            {"event": event, "outcome": "ok", "summary": text},
            scope=global_scope(owner), title=title,
            provenance=(), idempotent=False,
        )
        return record

    async def test_near_duplicates_are_superseded_with_a_link(
        self, memory_service
    ):
        canonical = await self._episode(
            memory_service, "identical page content from the same source")
        duplicate = await self._episode(
            memory_service, "identical page content from the same source")

        report = await Dreamer(memory_service).run(owner_key_id=OWNER)
        assert report.merged == 1
        assert report.before == 2
        assert report.after == 1
        assert report.reduction_pct == pytest.approx(50.0)

        merged = await memory_service.repo.get(
            duplicate.id, owner_key_id=OWNER)
        assert merged is not None
        assert merged.status is MemoryStatus.SUPERSEDED
        assert merged.superseded_by_id == canonical.id
        assert report.groups[0]["canonical_id"] == canonical.id

    async def test_different_events_are_never_merged(self, memory_service):
        await self._episode(
            memory_service, "identical text", event="search.completed")
        await self._episode(
            memory_service, "identical text", event="scrape.completed")
        report = await Dreamer(memory_service).run(owner_key_id=OWNER)
        assert report.merged == 0

    async def test_semantic_facts_are_not_touched(self, memory_service):
        await self._episode(memory_service, "same episode text")
        record, _ = await memory_service.record_fact(
            "Acme", "founded_in", "2010", scope=global_scope(),
            verification=Verification.USER_PROVIDED,
            provenance=(
                Provenance(
                    source_kind="user", source_id="test",
                    method="user_provided"),
            ),
        )
        report = await Dreamer(memory_service).run(owner_key_id=OWNER)
        assert report.merged == 0
        refreshed = await memory_service.repo.get(
            record.id, owner_key_id=OWNER)
        assert refreshed is not None
        assert refreshed.status is MemoryStatus.ACTIVE

    async def test_owner_isolation(self, memory_service):
        await self._episode(memory_service, "same text", owner=OWNER)
        await self._episode(memory_service, "same text", owner=OWNER)
        await self._episode(memory_service, "same text", owner=OTHER)
        report = await Dreamer(memory_service).run(owner_key_id=OWNER)
        assert report.merged == 1
        other = await memory_service.retrieve(
            "same text", owner_key_id=OTHER, types=(MemoryType.EPISODIC,))
        assert len(other) == 1, "dream merged across owners"

    async def test_report_is_explicit_about_retention(self, memory_service):
        await self._episode(memory_service, "text")
        report = (await Dreamer(memory_service).run(
            owner_key_id=OWNER)).to_dict()
        assert "superseded, not erased" in report["guarantee"]
        assert {"scanned", "merged", "expired", "purged", "before",
                "after", "reduction_pct"} <= set(report)

    async def test_dream_reduces_count_by_the_documented_margin(
        self, memory_service
    ):
        # Eight distinct records plus two duplicates of one of them: 10 -> 8,
        # exactly the 20% reduction the acceptance criteria describe.
        for index in range(8):
            await self._episode(
                memory_service,
                f"record number {index} discusses subject{index}")
        for _ in range(2):
            await self._episode(
                memory_service,
                "record number 0 discusses subject0")

        report = await Dreamer(memory_service).run(owner_key_id=OWNER)
        assert report.before == 10
        assert report.after == 8
        assert report.reduction_pct == pytest.approx(20.0)


# ================================================================= embeddings
class TestEmbeddingProviders:
    async def test_hash_embedder_is_deterministic_and_unit_norm(self):
        provider = HashingEmbeddingProvider(dimensions=64)
        first = (await provider.embed(["hello world"]))[0]
        second = (await provider.embed(["hello world"]))[0]
        assert first.vector == second.vector
        assert first.model == "jiro-hash-v1"
        norm = sum(value * value for value in first.vector) ** 0.5
        assert norm == pytest.approx(1.0)

    async def test_hash_embedder_distinguishes_texts(self):
        provider = HashingEmbeddingProvider(dimensions=64)
        left, right = await provider.embed(["alpha beta", "gamma delta"])
        assert left.vector != right.vector

    async def test_hash_embedder_rejects_tokenless_text(self):
        provider = HashingEmbeddingProvider(dimensions=64)
        with pytest.raises(MemoryProviderError):
            await provider.embed(["   "])

    def test_onnx_is_unavailable_without_a_model_file(self, tmp_path):
        assert OnnxEmbeddingProvider.available(
            str(tmp_path / "missing.onnx")) is False

    def test_build_adapter_respects_disabled_configuration(self):
        adapter = build_adapter(memory_config())
        assert adapter.available() is False
        assert "disabled" in (adapter.health.disabled_reason or "")

    def test_build_adapter_selects_the_hash_backend(self):
        config = memory_config(**{
            "embedding.enabled": True,
            "embedding.backend": "hash",
        })
        adapter = build_adapter(config)
        assert adapter.available() is True
        assert adapter.model_id == "jiro-hash-v1"

    def test_missing_onnx_backend_degrades_to_disabled(self):
        config = memory_config(**{
            "embedding.enabled": True,
            "embedding.backend": "onnx",
            "embedding.model_path": "definitely-missing.onnx",
        })
        adapter = build_adapter(config)
        assert adapter.available() is False
        assert "ONNX" in (adapter.health.disabled_reason or "")


class TestVectorIndex:
    async def test_index_reports_a_usable_backend(self, memory_db):
        index = MemoryVectorIndex(memory_db, dimensions=64)
        await index.ensure()
        assert index.describe()["backend"] in ("python", "sqlite-vec")
        assert index.describe()["dimensions"] == 64

    async def test_vector_search_returns_the_best_match(self, memory_db):
        config = memory_config(**{
            "embedding.enabled": True,
            "embedding.backend": "hash",
            "embedding.dimensions": 64,
        })
        repo = SqlMemoryRepository(memory_db)
        await repo.ensure_search_index()
        index = MemoryVectorIndex(memory_db, dimensions=64)
        service = MemoryService(
            repo, config, embeddings=build_adapter(config),
            vector_store=index)
        await service.initialize()
        await service.record_episode(
            {"event": "alpha event", "summary": "alpha alpha alpha"},
            scope=global_scope(OWNER), idempotent=False)
        await service.record_episode(
            {"event": "beta event", "summary": "beta beta beta"},
            scope=global_scope(OWNER), idempotent=False)

        result = await service.embed_pending()
        assert result["embedded"] >= 2
        hits = await service.vector_search("alpha", owner_key_id=OWNER)
        assert hits, "no vector hits after embedding"
        assert "alpha" in hits[0].record.content_text
        assert hits[0].match_reason == "vector similarity"
        assert await service.vector_search("alpha", owner_key_id=OTHER) == []
        assert await index.count() >= 2


# ==================================================================== recorder
class TestInteractionRecorder:
    async def test_search_becomes_an_episode_and_an_engine_stat(
        self, memory_service, memory_db
    ):
        recorder = InteractionRecorder(
            memory_service, engines=EngineTracker(memory_db))
        await recorder.record_search(
            query="python async", engine="google",
            results=[{"link": "https://example.com/a", "title": "A"}],
            duration_ms=12.5, owner_key_id=OWNER,
        )
        hits = await memory_service.retrieve(
            "python async", owner_key_id=OWNER, types=(MemoryType.EPISODIC,))
        assert len(hits) == 1
        episode = hits[0].record
        assert episode.content["event"] == "search.completed"
        assert episode.content["links"] == ["https://example.com/a"]
        assert episode.content["duration_ms"] == pytest.approx(12.5)

        stats = await recorder._engines.stats(
            query_pattern("python async"), owner_key_id=OWNER)
        assert stats[0].attempts == 1
        assert stats[0].successes == 1

    async def test_failed_search_is_recorded_as_failure(
        self, memory_service
    ):
        recorder = InteractionRecorder(memory_service)
        await recorder.record_search(
            query="broken", engine="google", status="error",
            error_code="engine_timeout", owner_key_id=OWNER,
        )
        hits = await memory_service.retrieve(
            "broken", owner_key_id=OWNER, types=(MemoryType.EPISODIC,))
        assert hits[0].record.content["event"] == "search.failed"
        assert hits[0].record.content["error_code"] == "engine_timeout"

    async def test_scrape_records_both_an_episode_and_a_snapshot(
        self, memory_service, memory_db
    ):
        temporal = TemporalIndex(memory_db)
        recorder = InteractionRecorder(memory_service, temporal=temporal)
        await recorder.record_scrape(
            url="https://example.com/page", title="Page",
            content="Hello world", owner_key_id=OWNER,
        )
        assert await temporal.count(owner_key_id=OWNER) == 1
        hits = await memory_service.retrieve(
            "example.com/page", owner_key_id=OWNER,
            types=(MemoryType.EPISODIC,))
        assert hits and hits[0].record.content["event"] == "scrape.completed"

    async def test_two_scrapes_are_two_episodes_but_one_snapshot(
        self, memory_service, memory_db
    ):
        temporal = TemporalIndex(memory_db)
        recorder = InteractionRecorder(memory_service, temporal=temporal)
        for _ in range(2):
            await recorder.record_scrape(
                url="https://example.com/page", content="unchanged",
                owner_key_id=OWNER)
        assert await temporal.count(owner_key_id=OWNER) == 1
        hits = await memory_service.retrieve(
            "example.com/page", owner_key_id=OWNER,
            types=(MemoryType.EPISODIC,))
        assert len(hits) == 2, "identical scrapes must not be collapsed"

    async def test_agent_run_is_recorded(self, memory_service):
        recorder = InteractionRecorder(memory_service)
        await recorder.record_agent(
            question="what is jiro", sources=["https://example.com"],
            steps=3, owner_key_id=OWNER)
        hits = await memory_service.retrieve(
            "what is jiro", owner_key_id=OWNER, types=(MemoryType.EPISODIC,))
        assert hits and hits[0].record.content["event"] == "agent.completed"


# ====================================================================== hooks
def _fake_request(recorder: Any, owner: Optional[str] = OWNER):
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(memory_recorder=recorder)),
        state=SimpleNamespace(auth=AuthContext({"id": owner} if owner else None)),
    )


class _ExplodingRecorder:
    async def record_search(self, **kwargs):
        raise RuntimeError("memory is down")

    async def record_scrape(self, **kwargs):
        raise RuntimeError("memory is down")


class TestHooks:
    async def test_a_memory_failure_never_escapes_the_hook(self):
        await hook_search(
            _fake_request(_ExplodingRecorder()), query="q", engine="google")
        await hook_scrape(
            _fake_request(_ExplodingRecorder()),
            url="https://example.com", payload={"content": "x"})

    async def test_no_recorder_is_a_no_op(self):
        await hook_search(_fake_request(None), query="q", engine="google")

    async def test_hook_uses_the_authenticated_owner(
        self, memory_service
    ):
        recorder = InteractionRecorder(memory_service)
        await hook_search(
            _fake_request(recorder), query="hook query", engine="google")
        assert await memory_service.retrieve(
            "hook query", owner_key_id=OWNER,
            types=(MemoryType.EPISODIC,))
        assert await memory_service.retrieve(
            "hook query", owner_key_id=OTHER,
            types=(MemoryType.EPISODIC,)) == []


# ======================================================================== API
async def _jiro_handler(request, exc):
    return JSONResponse(status_code=exc.status_code, content=exc.to_dict())


def _api_app(stack: Any, identity: Dict[str, str]) -> FastAPI:
    app = FastAPI()
    app.state.memory_stack = stack
    app.include_router(memory_router)
    app.add_exception_handler(JiroError, _jiro_handler)
    app.dependency_overrides[get_auth_context] = (
        lambda: AuthContext({"id": identity["id"]}))
    return app


@pytest_asyncio.fixture
async def memory_api(memory_db, tmp_path):
    settings = make_memory_settings(tmp_path)
    stack = await build_memory_service(settings, memory_db)
    assert stack is not None
    identity = {"id": OWNER}
    app = _api_app(stack, identity)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield SimpleNamespace(
            client=client, stack=stack, identity=identity, db=memory_db)
    await stack.close()


class TestMemoryAPI:
    async def test_fact_write_then_search(self, memory_api):
        response = await memory_api.client.post("/memory/facts", json={
            "subject": "Acme", "predicate": "founded_in", "object": "2010",
        })
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["memory"]["type"] == "semantic"
        assert payload["contradictions"] == []

        found = await memory_api.client.get(
            "/memory/search", params={"q": "Acme", "scope": "semantic"})
        assert found.status_code == 200
        assert found.json()["count"] == 1

    async def test_search_never_crosses_owners(self, memory_api):
        await memory_api.client.post("/memory/facts", json={
            "subject": "Secret", "predicate": "is_a", "object": "project",
        })
        memory_api.identity["id"] = OTHER
        theirs = await memory_api.client.get(
            "/memory/search", params={"q": "Secret"})
        assert theirs.json()["count"] == 0
        memory_api.identity["id"] = OWNER
        mine = await memory_api.client.get(
            "/memory/search", params={"q": "Secret"})
        assert mine.json()["count"] == 1

    async def test_snapshot_timeline_and_diff(self, memory_api):
        now = time.time()
        await memory_api.stack.temporal.record(
            "https://example.com/page", "Alpha\nBeta",
            owner_key_id=OWNER, fetched_at=now - 10 * 86400)
        created = await memory_api.client.post("/memory/snapshots", json={
            "url": "https://example.com/page",
            "content": "Alpha\nGamma", "title": "Page",
        })
        assert created.status_code == 200
        assert created.json()["created"] is True

        timeline = await memory_api.client.get(
            "/memory/timeline",
            params={"url": "https://example.com/page", "last": "30d"})
        assert timeline.status_code == 200
        assert timeline.json()["count"] == 2

        diff = await memory_api.client.get(
            "/memory/diff",
            params={"url": "https://example.com/page", "since": "5d"})
        assert diff.status_code == 200
        assert diff.json()["changed"] is True
        assert diff.json()["added_lines"] == ["Gamma"]

    async def test_trust_roundtrip(self, memory_api):
        recorded = await memory_api.client.post("/memory/trust", json={
            "domain": "https://www.example.com/path", "outcome": "good",
            "verified": True,
        })
        assert recorded.status_code == 200
        assert recorded.json()["domain"] == "example.com"
        assert recorded.json()["score"] > 0.5

        fetched = await memory_api.client.get(
            "/memory/trust", params={"domain": "example.com"})
        assert fetched.json()["known"] is True
        listing = await memory_api.client.get("/memory/trust")
        assert listing.json()["domains"][0]["domain"] == "example.com"

    async def test_extract_uses_the_offline_extractor_by_default(
        self, memory_api
    ):
        response = await memory_api.client.post("/memory/extract", json={
            "text": "Acme was founded in 2010.",
            "source_url": "https://example.com/acme",
        })
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["extractor"] == "deterministic"
        assert payload["found"] == 1
        assert payload["stored"] == 1

    async def test_stats_reports_every_subsystem(self, memory_api):
        await memory_api.client.post("/memory/facts", json={
            "subject": "Acme", "predicate": "founded_in", "object": "2010"})
        response = await memory_api.client.get("/memory/stats")
        assert response.status_code == 200
        payload = response.json()
        assert payload["memories"]["total"] == 1
        assert "hit_rate_since_start" in payload["retrieval"]
        assert "distribution" in payload["trust"]
        assert "snapshots" in payload["temporal"]
        assert "backend" in payload["vector_store"]
        assert "enabled" in payload["embedding"]

    async def test_engines_endpoint_reports_evidence(self, memory_api):
        for _ in range(3):
            await memory_api.stack.recorder.record_search(
                query="python async", engine="google",
                results=[{"link": "https://example.com"}],
                owner_key_id=OWNER)
        response = await memory_api.client.get(
            "/memory/engines", params={"q": "python async"})
        assert response.status_code == 200
        payload = response.json()
        assert payload["recommendation"]["engine"] == "google"
        assert payload["recommendation"]["attempts"] == 3
        assert payload["stats"][0]["engine"] == "google"

    async def test_ten_searches_are_recallable_with_scores(self, memory_api):
        for index in range(9):
            await memory_api.stack.recorder.record_search(
                query=f"unrelated topic {index}", engine="google",
                results=[{"link": f"https://example.com/{index}"}],
                owner_key_id=OWNER)
        await memory_api.stack.recorder.record_search(
            query="jirosearch pricing plans", engine="google",
            results=[{"link": "https://jiro.example/pricing",
                      "title": "Pricing"}],
            owner_key_id=OWNER)

        response = await memory_api.client.get(
            "/memory/search", params={"q": "jirosearch pricing"})
        assert response.status_code == 200
        payload = response.json()
        assert payload["count"] >= 1
        assert payload["hits"][0]["score"] > 0
        assert "jirosearch pricing" in payload["hits"][0]["title"].lower()

    async def test_five_verified_interactions_update_trust(self, memory_api):
        for _ in range(5):
            response = await memory_api.client.post("/memory/trust", json={
                "domain": "example.com", "outcome": "good",
                "verified": True,
            })
            assert response.status_code == 200
        payload = response.json()
        assert payload["interactions"] == 5
        assert payload["verified"] == 5
        assert payload["score"] > 0.5
        assert payload["posterior"]["alpha"] == pytest.approx(9.5)

    async def test_dream_endpoint_returns_a_report(self, memory_api):
        response = await memory_api.client.post("/memory/dream")
        assert response.status_code == 200
        payload = response.json()
        assert "guarantee" in payload
        assert payload["before"] == payload["after"] == 0

    async def test_forget_requires_a_selector(self, memory_api):
        response = await memory_api.client.post("/memory/forget", json={})
        assert response.status_code == 422
        assert response.json()["error_code"] == "memory_validation_error"

    async def test_forget_one_memory_hard_deletes_it(self, memory_api):
        created = await memory_api.client.post("/memory/facts", json={
            "subject": "Acme", "predicate": "founded_in", "object": "2010"})
        memory_id = created.json()["memory"]["id"]
        response = await memory_api.client.post(
            "/memory/forget", json={"memory_id": memory_id})
        assert response.status_code == 200
        assert response.json()["removed"]["memories"] == 1
        assert response.json()["verification"]["physical_erasure"] is True

        row = await memory_api.db.fetchone(
            "SELECT COUNT(*) AS n FROM memories WHERE id = ?", (memory_id,))
        assert row["n"] == 0, "hard delete left the row behind"

    async def test_forget_all_erases_every_table_for_one_owner(
        self, memory_api
    ):
        await memory_api.client.post("/memory/facts", json={
            "subject": "Acme", "predicate": "founded_in", "object": "2010"})
        await memory_api.client.post("/memory/trust", json={
            "domain": "example.com", "outcome": "good"})
        await memory_api.client.post("/memory/snapshots", json={
            "url": "https://example.com/page", "content": "body"})
        await memory_api.stack.recorder.record_search(
            query="q", engine="google",
            results=[{"link": "https://example.com"}],
            owner_key_id=OWNER)
        memory_api.identity["id"] = OTHER
        await memory_api.client.post("/memory/facts", json={
            "subject": "Other", "predicate": "is_a", "object": "project"})
        memory_api.identity["id"] = OWNER

        response = await memory_api.client.post(
            "/memory/forget", json={"all": True})
        assert response.status_code == 200
        removed = response.json()["removed"]
        assert removed["all_memories"] >= 1
        assert removed["trust_domains"] == 1
        assert removed["all_snapshots"] == 1
        assert removed["engine_rows"] == 1

        for table in ("memories", "memory_domain_trust",
                      "memory_url_snapshots", "memory_engine_stats"):
            row = await memory_api.db.fetchone(
                f"SELECT COUNT(*) AS n FROM {table} WHERE owner_key_id = ?",
                (OWNER,))
            assert row["n"] == 0, f"{table} retained rows after forget"

        memory_api.identity["id"] = OTHER
        found = await memory_api.client.get(
            "/memory/search", params={"q": "Other"})
        assert found.json()["count"] == 1, "forget crossed an owner boundary"

    async def test_disabled_memory_returns_503(self):
        app = FastAPI()
        app.include_router(memory_router)
        app.add_exception_handler(JiroError, _jiro_handler)
        app.dependency_overrides[get_auth_context] = (
            lambda: AuthContext({"id": OWNER}))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/memory/stats")
        assert response.status_code == 503
        assert response.json()["error_code"] == "memory_unavailable"


# ================================================================== app/config
class TestMemoryStack:
    async def test_schema_contains_the_t4_tables(self, memory_db):
        await memory_db.verify_schema([
            "memory_domain_trust", "memory_url_snapshots",
            "memory_engine_stats",
        ])

    async def test_dedicated_database_file_is_supported(
        self, tmp_path
    ):
        main = Database(str(tmp_path / "main.db"))
        await main.connect()
        try:
            settings = make_memory_settings(
                tmp_path, memory={"database_path": "jiro_memory.db"})
            stack = await build_memory_service(settings, main)
            assert stack is not None
            assert stack.database is not None
            record, _ = await stack.service.record_fact(
                "Acme", "founded_in", "2010", scope=global_scope(None),
                verification=Verification.USER_PROVIDED,
                provenance=(
                    Provenance(
                        source_kind="user", source_id="test",
                        method="user_provided"),
                ),
            )
            assert record.id
            await stack.close()
            assert (tmp_path / "jiro_memory.db").exists()
            row = await main.fetchone(
                "SELECT COUNT(*) AS n FROM memories")
            assert row["n"] == 0, "memory leaked into the application database"
        finally:
            await main.close()

    def test_new_config_keys_have_documented_defaults(self):
        config = memory_config()
        assert config.database_path == ""
        assert config.dream_interval_seconds == 3600.0
        assert config.dream_near_duplicate_threshold == 0.85
        assert config.trust_prior_alpha == 2.0
        assert config.engine_min_attempts == 3
        assert config.temporal_max_content_chars == 200_000
        assert config.embedding_backend == "auto"

    def test_unknown_embedding_backend_is_rejected(self, tmp_path):
        settings = make_memory_settings(
            tmp_path, memory={"embedding": {"backend": "gpt"}})
        with pytest.raises(MemoryValidationError):
            MemoryConfig.from_settings(settings)

    def test_dream_threshold_out_of_range_is_rejected(self, tmp_path):
        settings = make_memory_settings(
            tmp_path, memory={"dream": {"near_duplicate_threshold": 0.1}})
        with pytest.raises(MemoryValidationError):
            MemoryConfig.from_settings(settings)
