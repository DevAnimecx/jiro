"""T9: trust graph, reputation signals, report, override, CLI and REST."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from typer.testing import CliRunner

from jiro.auth import AuthContext
from jiro.memory.errors import MemoryValidationError
from jiro.memory.trust import TrustOverride, TrustStore, normalise_domain
from jiro.query.config import web_query_config
from jiro.query.executor import WebQueryExecutor
from jiro.server.deps import get_auth_context
from jiro.trust import (
    DomainSignal,
    SourceClaim,
    TrustEngine,
    TrustGraph,
    beta_interval,
    build_report,
    derive_signals,
)
from jiro.trust.api import router as trust_router
from jiro.trust.cli import trust_app

NOW = 1796083200.0  # 2026-12-01T00:00:00Z
DAY = 86400.0


def claim(
    domain: str, text: str, *, age_days: Optional[float] = None,
    topic: str = "funding",
) -> SourceClaim:
    return SourceClaim(
        domain=domain, text=text, age_days=age_days, topic=topic)


MAJORITY = "Indian startup funding reached 4.2 billion dollars in Q4 2026"
OUTLIER = "Indian startup funding reached 2.1 billion dollars in Q4 2026"


class FakeOrchestrator:
    def __init__(self, rows: List[Dict[str, Any]]) -> None:
        self.rows = rows
        self.calls: List[Any] = []

    async def search(self, request: Any) -> Any:
        self.calls.append(request)
        return SimpleNamespace(
            search_metadata={"engine": "google"},
            organic_results=self.rows,
        )


def row(domain: str, text: str, position: int = 1) -> Dict[str, Any]:
    return {
        "position": position,
        "title": f"{domain} report",
        "link": f"https://{domain}/story",
        "snippet": text,
        # Relative to the wall clock so freshness assertions never rot.
        "date": time.strftime("%Y-%m-%d", time.gmtime(time.time() - DAY)),
    }


# --------------------------------------------------------------- signals


class TestSignals:
    def test_agreement_corroborates(self) -> None:
        report = derive_signals([
            claim("alpha.example", MAJORITY),
            claim("beta.example", MAJORITY),
        ], now=NOW)
        assert len(report.relations) == 1
        assert report.relations[0].kind == "corroborates"
        assert report.signals["alpha.example"].accuracy == 1.0
        assert report.signals["alpha.example"].agreements == 1
        assert report.signals["alpha.example"].contradictions == 0

    def test_numeric_clash_contradicts(self) -> None:
        report = derive_signals([
            claim("alpha.example", MAJORITY),
            claim("outlier.example", OUTLIER),
        ], now=NOW)
        assert report.relations[0].kind == "contradicts"
        assert report.signals["outlier.example"].accuracy == 0.0
        assert report.signals["outlier.example"].contradictions == 1

    def test_three_agreeing_sources_isolate_one_outlier(self) -> None:
        report = derive_signals([
            claim("alpha.example", MAJORITY),
            claim("beta.example", MAJORITY),
            claim("gamma.example", MAJORITY),
            claim("outlier.example", OUTLIER),
        ], now=NOW)
        outlier = report.signals["outlier.example"]
        assert outlier.contradictions == 3
        assert outlier.agreements == 0
        assert outlier.accuracy == 0.0
        assert outlier.outcome() == "bad"
        for domain in ("alpha.example", "beta.example", "gamma.example"):
            signal = report.signals[domain]
            assert signal.agreements == 2
            assert signal.contradictions == 1
            assert signal.accuracy == pytest.approx(2 / 3)
            assert signal.outcome() == "good"

    def test_same_domain_is_never_corroboration(self) -> None:
        report = derive_signals([
            claim("alpha.example", MAJORITY),
            claim("alpha.example", MAJORITY),
        ], now=NOW)
        assert report.relations == []
        assert report.signals["alpha.example"].mentions == 2
        assert report.signals["alpha.example"].agreements == 0

    def test_unrelated_claims_do_not_create_relations(self) -> None:
        report = derive_signals([
            claim("alpha.example", "Startup funding reached four billion"),
            claim("beta.example", "A completely different story about rockets"),
        ], now=NOW)
        assert report.relations == []

    def test_freshness_decays_with_age(self) -> None:
        fresh = derive_signals(
            [claim("alpha.example", MAJORITY, age_days=0)], now=NOW)
        month = derive_signals(
            [claim("alpha.example", MAJORITY, age_days=30)], now=NOW)
        quarter = derive_signals(
            [claim("alpha.example", MAJORITY, age_days=60)], now=NOW)
        assert fresh.signals["alpha.example"].freshness == pytest.approx(1.0)
        assert month.signals["alpha.example"].freshness == pytest.approx(0.5)
        assert quarter.signals["alpha.example"].freshness == pytest.approx(0.25)

    def test_undated_claim_gets_neutral_freshness(self) -> None:
        report = derive_signals([claim("alpha.example", MAJORITY)], now=NOW)
        assert report.signals["alpha.example"].freshness == 0.5

    def test_invalid_domain_is_skipped_not_fatal(self) -> None:
        report = derive_signals([
            claim("not a domain", MAJORITY),
            claim("alpha.example", MAJORITY),
        ], now=NOW)
        assert list(report.signals) == ["alpha.example"]
        assert report.unknown == ["not a domain"]

    def test_relations_are_deterministic(self) -> None:
        first = derive_signals([
            claim("zeta.example", MAJORITY),
            claim("alpha.example", MAJORITY),
        ], now=NOW)
        second = derive_signals([
            claim("alpha.example", MAJORITY),
            claim("zeta.example", MAJORITY),
        ], now=NOW)
        assert [r.to_dict() for r in first.relations] == [
            r.to_dict() for r in second.relations]

    def test_signal_quality_and_weight_are_bounded(self) -> None:
        good = DomainSignal(domain="a.example", accuracy=1.0, freshness=1.0,
                            consistency=1.0, corroboration=1.0)
        bad = DomainSignal(domain="b.example", accuracy=0.0, freshness=0.0,
                           consistency=0.0, corroboration=0.0,
                           contradictions=9)
        assert good.outcome() == "good"
        assert bad.outcome() == "bad"
        assert 0.2 <= good.weight() <= 0.9
        assert 0.2 <= bad.weight() <= 0.9
        assert 0.45 < DomainSignal(domain="c.example").quality < 0.65

    def test_report_dict_is_json_serialisable(self) -> None:
        import json

        payload = derive_signals([
            claim("alpha.example", MAJORITY),
            claim("outlier.example", OUTLIER),
        ], now=NOW).to_dict()
        json.dumps(payload)
        assert payload["signals"]["outlier.example"]["outcome"] == "bad"


# --------------------------------------------------------------- graph


class TestTrustGraph:
    async def test_link_accumulates_repeated_evidence(self, db) -> None:
        graph = TrustGraph(db, clock=lambda: NOW)
        await graph.link("alpha.example", "beta.example",
                         topic="funding", now=NOW)
        edge = await graph.link(
            "beta.example", "alpha.example", topic="funding", now=NOW + 10)
        assert edge.source == "alpha.example"
        assert edge.target == "beta.example"
        assert edge.observations == 2
        assert edge.weight == pytest.approx(2.0)
        assert edge.last_seen == NOW + 10

    async def test_same_domain_edge_is_rejected(self, db) -> None:
        with pytest.raises(MemoryValidationError):
            await TrustGraph(db).link("alpha.example", "alpha.example")

    async def test_unknown_edge_kind_is_rejected(self, db) -> None:
        with pytest.raises(MemoryValidationError):
            await TrustGraph(db).link(
                "alpha.example", "beta.example", kind="maybe")

    async def test_edges_are_returned_from_both_sides(self, db) -> None:
        graph = TrustGraph(db, clock=lambda: NOW)
        await graph.link("alpha.example", "beta.example", now=NOW)
        assert len(await graph.edges_for("alpha.example")) == 1
        assert len(await graph.edges_for("beta.example")) == 1

    async def test_neighbours_and_stats(self, db) -> None:
        graph = TrustGraph(db, clock=lambda: NOW)
        await graph.link("alpha.example", "beta.example", now=NOW)
        await graph.link("alpha.example", "gamma.example",
                         kind="contradicts", now=NOW)
        assert set(await graph.neighbours("alpha.example")) == {
            "beta.example", "gamma.example"}
        assert await graph.neighbours(
            "alpha.example", kind="contradicts") == ["gamma.example"]
        stats = await graph.stats()
        assert stats == {
            "domains": 3, "edges": 2,
            "corroborations": 1, "contradictions": 1,
        }

    async def test_graph_is_owner_scoped(self, db) -> None:
        graph = TrustGraph(db, clock=lambda: NOW)
        await graph.link("alpha.example", "beta.example",
                         owner_key_id="owner-a", now=NOW)
        assert await graph.edges_for("alpha.example") == []
        assert len(await graph.edges_for(
            "alpha.example", owner_key_id="owner-a")) == 1

    async def test_node_includes_trust_and_edges(self, db) -> None:
        graph = TrustGraph(db, clock=lambda: NOW)
        store = TrustStore(db, clock=lambda: NOW)
        await graph.link("alpha.example", "beta.example", now=NOW)
        await store.record("alpha.example", outcome="good", now=NOW)
        node = await graph.node("alpha.example", store=store)
        assert node["domain"] == "alpha.example"
        assert node["trust"]["score"] > 0.5
        assert node["corroborators"] == ["beta.example"]

    async def test_forget_removes_edges(self, db) -> None:
        graph = TrustGraph(db, clock=lambda: NOW)
        await graph.link("alpha.example", "beta.example", now=NOW)
        assert await graph.forget() == 1
        assert await graph.stats() == {
            "domains": 0, "edges": 0,
            "corroborations": 0, "contradictions": 0,
        }


# --------------------------------------------------------------- engine


class TestTrustEngine:
    async def test_observe_updates_posterior_and_edges(self, db) -> None:
        engine = TrustEngine(db, clock=lambda: NOW)
        report = await engine.observe([
            claim("alpha.example", MAJORITY),
            claim("beta.example", MAJORITY),
        ], now=NOW)
        assert len(report.relations) == 1
        alpha = await engine.get("alpha.example")
        assert alpha.interactions == 1
        assert alpha.score > 0.5
        assert alpha.components["accuracy"] == pytest.approx(0.65)
        assert len(await engine.graph.edges_for("alpha.example")) == 1

    async def test_twenty_searches_land_in_calibrated_range(self, db) -> None:
        engine = TrustEngine(db, clock=lambda: NOW)
        facts = [
            SimpleNamespace(
                text=MAJORITY, domain=domain,
                url=f"https://{domain}/story", freshness_days=1.0)
            for domain in (
                "techcrunch.com", "yourstory.com", "inc42.com",
                "entrackr.com", "business-standard.com")
        ]
        for index in range(20):
            await engine.record_query(
                facts, "Indian startup funding", now=NOW + index * DAY)
        top = await engine.top(limit=5)
        assert len(top) == 5
        for score in top:
            assert 0.7 <= score.score <= 0.95, score.to_dict()
            assert score.interactions == 20

    async def test_contradicting_domain_score_drops(self, db) -> None:
        engine = TrustEngine(db, clock=lambda: NOW)
        claims = [
            claim("alpha.example", MAJORITY),
            claim("beta.example", MAJORITY),
            claim("gamma.example", MAJORITY),
            claim("outlier.example", OUTLIER),
        ]
        for index in range(5):
            await engine.observe(claims, now=NOW + index * DAY)
        outlier = await engine.get("outlier.example")
        majority = await engine.get("alpha.example")
        assert outlier.score < 0.35
        assert majority.score > 0.7
        assert majority.score - outlier.score > 0.35
        edges = await engine.graph.edges_for(
            "outlier.example", kind="contradicts")
        assert len(edges) == 3

    async def test_override_persists_and_wins(self, db) -> None:
        engine = TrustEngine(db, clock=lambda: NOW)
        await engine.observe([
            claim("alpha.example", MAJORITY),
            claim("beta.example", MAJORITY),
        ], now=NOW)
        updated = await engine.override(
            "alpha.example", 0.3, reason="editorial decision", now=NOW)
        assert updated.score == pytest.approx(0.3)
        assert updated.overridden is True
        again = await engine.get("alpha.example")
        assert again.score == pytest.approx(0.3)
        assert again.overridden is True
        stored = await engine.overrides()
        assert stored == [TrustOverride(
            domain="alpha.example", score=0.3,
            reason="editorial decision",
            created_at=NOW, updated_at=NOW)]

    async def test_clear_override_restores_posterior(self, db) -> None:
        engine = TrustEngine(db, clock=lambda: NOW)
        await engine.override("alpha.example", 0.2, now=NOW)
        assert await engine.clear_override("alpha.example") is True
        restored = await engine.get("alpha.example")
        assert restored.overridden is False
        assert restored.score == pytest.approx(0.5)
        assert await engine.clear_override("alpha.example") is False

    async def test_override_score_is_validated(self, db) -> None:
        engine = TrustEngine(db)
        with pytest.raises(MemoryValidationError):
            await engine.override("alpha.example", 1.2)
        with pytest.raises(MemoryValidationError):
            await engine.override("not a domain", 0.3)

    async def test_override_changes_web_query_trust_filter(
        self, db, settings,
    ) -> None:
        engine = TrustEngine(db, clock=lambda: NOW)
        sql = (
            "SELECT facts FROM web WHERE topic = 'funding'"
            " AND trust > 0.8 LIMIT 5")

        async def run() -> Any:
            executor = WebQueryExecutor(
                settings, FakeOrchestrator([row("alpha.example", MAJORITY)]),
                trust=engine, config=web_query_config(fetch_top=0))
            return await executor.run(sql)

        blocked = await run()
        assert blocked.facts == []
        assert blocked.diagnostics["excluded"]["trust"] == 1

        await engine.override("alpha.example", 0.95, now=NOW)
        allowed = await run()
        assert allowed.facts
        assert {fact.domain for fact in allowed.facts} == {"alpha.example"}
        assert allowed.facts[0].trust == pytest.approx(0.95)

    async def test_trust_recording_is_skipped_when_disabled(
        self, db, settings,
    ) -> None:
        engine = TrustEngine(db, clock=lambda: NOW)
        executor = WebQueryExecutor(
            settings, FakeOrchestrator([row("alpha.example", MAJORITY)]),
            trust=engine,
            config=web_query_config(fetch_top=0, record_trust=False))
        result = await executor.run(
            "SELECT facts FROM web WHERE topic = 'funding'")
        assert result.facts
        assert result.diagnostics["trust_recorded"] == 0
        assert await engine.top(limit=5) == []

    async def test_web_query_records_trust_by_default(self, db, settings) -> None:
        engine = TrustEngine(db, clock=lambda: NOW)
        executor = WebQueryExecutor(
            settings,
            FakeOrchestrator([
                row("alpha.example", MAJORITY, 1),
                row("beta.example", MAJORITY, 2),
            ]),
            trust=engine, config=web_query_config(fetch_top=0))
        result = await executor.run(
            "SELECT facts FROM web WHERE topic = 'funding'")
        assert result.facts
        assert result.diagnostics["trust_recorded"] == 2
        score = await engine.get("alpha.example")
        assert score.interactions == 1
        assert score.known is True
        assert score.components["freshness"] > 0.55

    async def test_lone_source_is_not_recorded(self, db, settings) -> None:
        engine = TrustEngine(db, clock=lambda: NOW)
        executor = WebQueryExecutor(
            settings, FakeOrchestrator([row("alpha.example", MAJORITY)]),
            trust=engine, config=web_query_config(fetch_top=0))
        result = await executor.run(
            "SELECT facts FROM web WHERE topic = 'funding'")
        assert result.facts
        assert result.diagnostics["trust_recorded"] == 0
        assert await engine.top(limit=5) == []

    async def test_forget_clears_scores_overrides_and_edges(self, db) -> None:
        engine = TrustEngine(db, clock=lambda: NOW)
        await engine.observe([
            claim("alpha.example", MAJORITY),
            claim("beta.example", MAJORITY),
        ], now=NOW)
        await engine.override("alpha.example", 0.3, now=NOW)
        assert await engine.forget() == 2
        assert await engine.top(limit=5) == []
        assert await engine.overrides() == []
        assert await engine.graph.stats() == {
            "domains": 0, "edges": 0,
            "corroborations": 0, "contradictions": 0,
        }


# --------------------------------------------------------------- report


class TestTrustReport:
    async def test_interval_narrows_with_evidence(self) -> None:
        wide = beta_interval(2, 2)
        narrow = beta_interval(20, 2)
        assert wide[0] < narrow[0]
        assert (wide[1] - wide[0]) > (narrow[1] - narrow[0])
        low, high = beta_interval(0.1, 0.1)
        assert 0.0 <= low <= high <= 1.0

    async def test_report_is_ranked_with_intervals(self, db) -> None:
        engine = TrustEngine(db, clock=lambda: NOW)
        for index in range(10):
            await engine.observe([
                claim("alpha.example", MAJORITY),
                claim("beta.example", MAJORITY),
            ], now=NOW + index * DAY)
        report = await build_report(engine.store, now=NOW + 11 * DAY)
        assert len(report.entries) == 2
        assert [entry.rank for entry in report.entries] == [1, 2]
        for entry in report.entries:
            assert entry.ci_low < entry.score < entry.ci_high
            assert 0.0 <= entry.ci_low and entry.ci_high <= 1.0
        assert report.entries[0].score >= report.entries[1].score

    async def test_report_window_excludes_old_observations(self, db) -> None:
        engine = TrustEngine(db, clock=lambda: NOW)
        await engine.observe([
            claim("old.example", MAJORITY),
            claim("alpha.example", MAJORITY),
        ], now=NOW - 60 * DAY)
        report = await build_report(
            engine.store, days=30, now=NOW)
        assert report.entries == []
        all_time = await build_report(engine.store, days=0, now=NOW)
        assert {entry.domain for entry in all_time.entries} == {
            "old.example", "alpha.example"}

    async def test_report_includes_override_with_zero_width_interval(
        self, db,
    ) -> None:
        engine = TrustEngine(db, clock=lambda: NOW)
        await engine.override(
            "pinned.example", 0.42, reason="manual", now=NOW)
        report = await build_report(engine.store, now=NOW + DAY)
        entry = report.entries[0]
        assert entry.domain == "pinned.example"
        assert entry.overridden is True
        assert entry.ci_low == entry.ci_high == pytest.approx(0.42)
        assert report.to_dict()["domains"][0]["confidence_interval"] == {
            "low": 0.42, "high": 0.42, "level": 0.95}

    async def test_report_payload_is_json_serialisable(self, db) -> None:
        import json

        engine = TrustEngine(db, clock=lambda: NOW)
        await engine.observe([
            claim("alpha.example", MAJORITY),
            claim("beta.example", MAJORITY),
        ], now=NOW)
        payload = (await build_report(engine.store, now=NOW)).to_dict()
        json.dumps(payload)
        assert payload["window_days"] == 30


# --------------------------------------------------------------- CLI


def _patch_cli(monkeypatch, settings) -> None:
    import jiro.trust.cli as cli_trust

    def with_trust(action):
        async def run():
            from jiro.db import Database

            db = Database(settings.db_path)
            await db.connect()
            try:
                return await action(TrustEngine(db))
            finally:
                await db.close()

        return run()

    monkeypatch.setattr(cli_trust, "_with_trust", with_trust)


def _seed(settings, claims: List[SourceClaim], *, now: float = NOW) -> None:
    async def run() -> None:
        from jiro.db import Database

        db = Database(settings.db_path)
        await db.connect()
        try:
            await TrustEngine(db, clock=lambda: now).observe(claims, now=now)
        finally:
            await db.close()

    asyncio.run(run())


def test_cli_report_renders_confidence_intervals(monkeypatch, settings) -> None:
    _seed(settings, [
        claim("alpha.example", MAJORITY),
        claim("beta.example", MAJORITY),
    ])
    _patch_cli(monkeypatch, settings)
    result = CliRunner().invoke(trust_app, ["--report"])
    assert result.exit_code == 0, result.output
    assert "Top reliable sources" in result.output
    assert "95% CI" in result.output
    assert "alpha.example" in result.output
    assert "Beta(2.0, 2.0)" in result.output


def test_cli_set_persists_override(monkeypatch, settings) -> None:
    _patch_cli(monkeypatch, settings)
    result = CliRunner().invoke(
        trust_app,
        ["--set", "example.com", "--score", "0.3",
         "--reason", "known low quality"],
    )
    assert result.exit_code == 0, result.output
    assert "example.com" in result.output
    assert "0.300" in result.output

    async def read() -> Any:
        from jiro.db import Database

        db = Database(settings.db_path)
        await db.connect()
        try:
            return await TrustEngine(db).get("example.com")
        finally:
            await db.close()

    score = asyncio.run(read())
    assert score.score == pytest.approx(0.3)
    assert score.overridden is True


def test_cli_set_requires_score(monkeypatch, settings) -> None:
    _patch_cli(monkeypatch, settings)
    result = CliRunner().invoke(
        trust_app, ["--set", "example.com"])
    assert result.exit_code == 2
    assert "--set needs --score" in result.output


def test_cli_override_affects_web_query(monkeypatch, settings) -> None:
    _patch_cli(monkeypatch, settings)
    result = CliRunner().invoke(
        trust_app, ["--set", "example.com", "--score", "0.95"])
    assert result.exit_code == 0, result.output

    async def run() -> Any:
        from jiro.db import Database

        db = Database(settings.db_path)
        await db.connect()
        try:
            engine = TrustEngine(db)
            executor = WebQueryExecutor(
                settings, FakeOrchestrator([row("example.com", MAJORITY)]),
                trust=engine, config=web_query_config(fetch_top=0))
            return await executor.run(
                "SELECT facts FROM web WHERE topic = 'funding'"
                " AND trust > 0.8")
        finally:
            await db.close()

    query = asyncio.run(run())
    assert query.facts
    assert {fact.domain for fact in query.facts} == {"example.com"}
    assert query.facts[0].trust == pytest.approx(0.95)


def test_cli_clear_override(monkeypatch, settings) -> None:
    async def seed() -> None:
        from jiro.db import Database

        db = Database(settings.db_path)
        await db.connect()
        try:
            await TrustEngine(db, clock=lambda: NOW).override(
                "example.com", 0.2, reason="temporary", now=NOW)
        finally:
            await db.close()

    asyncio.run(seed())
    _patch_cli(monkeypatch, settings)
    result = CliRunner().invoke(trust_app, ["--clear", "example.com"])
    assert result.exit_code == 0, result.output
    assert "cleared" in result.output
    assert "0.500" in result.output


def test_cli_json_report(monkeypatch, settings) -> None:
    _seed(settings, [
        claim("alpha.example", MAJORITY),
        claim("beta.example", MAJORITY),
    ])
    _patch_cli(monkeypatch, settings)
    result = CliRunner().invoke(trust_app, ["--report", "--json"])
    assert result.exit_code == 0, result.output
    assert '"domains"' in result.output
    assert '"confidence_interval"' in result.output


def test_cli_domain_view(monkeypatch, settings) -> None:
    _seed(settings, [
        claim("alpha.example", MAJORITY),
        claim("beta.example", MAJORITY),
    ])
    _patch_cli(monkeypatch, settings)
    result = CliRunner().invoke(trust_app, ["alpha.example"])
    assert result.exit_code == 0, result.output
    assert "alpha.example" in result.output
    assert "Graph edges" in result.output
    assert "beta.example" in result.output


# --------------------------------------------------------------- API


@pytest_asyncio.fixture
async def trust_api(db):
    app = FastAPI()
    app.state.db = db
    identity = {"id": "owner-a"}
    app.include_router(trust_router)
    app.dependency_overrides[get_auth_context] = (
        lambda: AuthContext({"id": identity["id"]}))
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield SimpleNamespace(client=client, identity=identity, db=db)


class TestTrustAPI:
    async def test_domain_returns_trust_and_edges(self, trust_api) -> None:
        engine = TrustEngine(trust_api.db, clock=lambda: NOW)
        await engine.observe([
            claim("alpha.example", MAJORITY),
            claim("beta.example", MAJORITY),
        ], now=NOW, owner_key_id="owner-a")
        response = await trust_api.client.get(
            "/trust", params={"domain": "alpha.example"})
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["domain"] == "alpha.example"
        assert payload["score"] > 0.5
        assert payload["corroborators"] == ["beta.example"]

    async def test_report_endpoint(self, trust_api) -> None:
        engine = TrustEngine(trust_api.db, clock=lambda: NOW)
        await engine.observe([
            claim("alpha.example", MAJORITY),
            claim("beta.example", MAJORITY),
        ], now=NOW, owner_key_id="owner-a")
        response = await trust_api.client.get(
            "/trust/report", params={"days": 0})
        assert response.status_code == 200, response.text
        payload = response.json()
        assert [item["domain"] for item in payload["domains"]] == [
            "alpha.example", "beta.example"]
        assert payload["domains"][0]["confidence_interval"]["level"] == 0.95

    async def test_override_endpoint_round_trip(self, trust_api) -> None:
        created = await trust_api.client.post(
            "/trust/override",
            json={"domain": "example.com", "score": 0.3,
                  "reason": "low quality"},
        )
        assert created.status_code == 200, created.text
        assert created.json()["overridden"] is True

        read = await trust_api.client.get(
            "/trust", params={"domain": "example.com"})
        assert read.json()["score"] == pytest.approx(0.3)

        cleared = await trust_api.client.delete(
            "/trust/override", params={"domain": "example.com"})
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["removed"] is True
        assert cleared.json()["overridden"] is False
        assert cleared.json()["score"] == pytest.approx(0.5)

    async def test_override_rejects_out_of_range(self, trust_api) -> None:
        response = await trust_api.client.post(
            "/trust/override",
            json={"domain": "example.com", "score": 2.0},
        )
        assert response.status_code == 422

    async def test_override_is_owner_scoped(self, trust_api) -> None:
        await trust_api.client.post(
            "/trust/override",
            json={"domain": "example.com", "score": 0.3},
        )
        trust_api.identity["id"] = "owner-b"
        response = await trust_api.client.get(
            "/trust", params={"domain": "example.com"})
        assert response.json()["overridden"] is False
        assert response.json()["score"] == pytest.approx(0.5)

    async def test_graph_endpoint_filters_kind(self, trust_api) -> None:
        engine = TrustEngine(trust_api.db, clock=lambda: NOW)
        await engine.observe([
            claim("alpha.example", MAJORITY),
            claim("beta.example", MAJORITY),
            claim("outlier.example", OUTLIER),
        ], now=NOW, owner_key_id="owner-a")
        response = await trust_api.client.get(
            "/trust/graph",
            params={"domain": "alpha.example", "kind": "contradicts"},
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["edges"]
        assert all(edge["kind"] == "contradicts" for edge in payload["edges"])
        assert payload["contradictors"] == ["outlier.example"]

    async def test_invalid_domain_returns_422(self, trust_api) -> None:
        response = await trust_api.client.get(
            "/trust", params={"domain": "not a domain"})
        assert response.status_code == 422


# --------------------------------------------------------------- normaliser


def test_normaliser_used_by_the_graph() -> None:
    assert normalise_domain("https://news.example.com/x") == "example.com"
