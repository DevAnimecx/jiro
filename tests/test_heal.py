"""Tests for self-healing scrapers (``jiro/heal``).

The acceptance path is covered end to end: a page whose CSS classes were
renamed is detected on the next observation, a candidate is generated from the
new DOM, validated against three sample pages, hot-patched into SQLite and
recorded with a before/after diff.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, List, Optional

import pytest
import pytest_asyncio
from typer.testing import CliRunner

from jiro.cli import app
from jiro.db import Database
from jiro.heal.app import build_heal_manager
from jiro.heal.config import HealConfig, heal_config
from jiro.heal.detector import detect_failure
from jiro.heal.errors import HealConfigError
from jiro.heal.extract import extract_records, missing_required
from jiro.heal.integration import HealableExtractor
from jiro.heal.manager import HealManager
from jiro.heal.patch import HealStore
from jiro.heal.repair import heuristic_repair, repair_schema
from jiro.heal.types import (
    FailureKind,
    FieldSelector,
    HealPatch,
    HealSample,
    HealStatus,
    ScraperSchema,
    new_patch_id,
    schema_diff,
)
from jiro.heal.validate import validate_schema


# --------------------------------------------------------------------- fixtures

def demo_page(
    container: str = "result-card",
    title: str = "title",
    snippet: str = "snippet",
    rows: int = 2,
) -> str:
    items = "".join(
        f'<div class="{container}">'
        f'<h3 class="{title}">Result {index}</h3>'
        f'<a href="https://example.test/{index}">open {index}</a>'
        f'<p class="{snippet}">Snippet {index}</p>'
        "</div>"
        for index in range(rows)
    )
    return f"<html><body><main>{items}</main></body></html>"


def broken_page(rows: int = 2) -> str:
    return demo_page("result-tile", "headline", "summary", rows)


def demo_schema(name: str = "demo") -> ScraperSchema:
    return ScraperSchema(
        name=name,
        container="div.result-card",
        fields={
            "title": FieldSelector("h3.title"),
            "link": FieldSelector("a", attr="href"),
            "snippet": FieldSelector("p.snippet"),
        },
    )


@pytest_asyncio.fixture
async def heal_db(tmp_path: Any) -> Any:
    database = Database(str(tmp_path / "heal.db"))
    await database.connect()
    try:
        yield database
    finally:
        await database.close()


@pytest_asyncio.fixture
async def manager(heal_db: Database) -> HealManager:
    healer = HealManager(heal_db, config=heal_config())
    await healer.prepare()
    healer.register(demo_schema())
    return healer


# ------------------------------------------------------------------------ types

def test_schema_json_roundtrip() -> None:
    schema = demo_schema()
    restored = ScraperSchema.from_dict(json.loads(schema.to_json()))
    assert restored == schema
    assert restored.selectors["title"] == "h3.title"


def test_schema_accepts_string_field() -> None:
    schema = ScraperSchema.from_dict({
        "name": "x", "fields": {"title": "h3"}})
    assert schema.fields["title"] == FieldSelector("h3")


def test_schema_rejects_empty_fields() -> None:
    with pytest.raises(ValueError):
        ScraperSchema.from_dict({"name": "x", "fields": {}})


def test_schema_diff_names_versions() -> None:
    before = demo_schema()
    after = before.with_fields(
        {**before.fields, "title": FieldSelector("h3.headline")})
    diff = schema_diff(before, after)
    assert "demo@v1" in diff
    assert "demo@v2" in diff
    assert "h3.headline" in diff


# --------------------------------------------------------------------- extract

def test_extract_records_scoped_to_container() -> None:
    records = extract_records(demo_page(), demo_schema())
    assert len(records) == 2
    assert records[0]["title"] == "Result 0"
    assert records[0]["link"] == "https://example.test/0"
    assert records[1]["snippet"] == "Snippet 1"


def test_extract_records_many_field() -> None:
    schema = ScraperSchema(
        name="tags", container="div.result-card",
        fields={"tag": FieldSelector("p", many=True)})
    records = extract_records(demo_page(), schema)
    assert records[0]["tag"] == ["Snippet 0"]


def test_missing_required_reports_field() -> None:
    schema = demo_schema()
    record = {"title": "", "link": "x", "snippet": "y"}
    assert missing_required(record, schema) == ["title"]


def test_extract_returns_nothing_for_renamed_container() -> None:
    assert extract_records(broken_page(), demo_schema()) == []


# -------------------------------------------------------------------- detector

def test_detect_healthy_page() -> None:
    assert detect_failure("demo", demo_page(), demo_schema()) is None


def test_detect_layout_shift_when_container_renamed() -> None:
    failure = detect_failure("demo", broken_page(), demo_schema())
    assert failure is not None
    assert failure.kind is FailureKind.LAYOUT_SHIFT
    assert failure.healable is True
    assert "result-card" in failure.detail


def test_detect_missing_field() -> None:
    page = demo_page(title="other")
    failure = detect_failure("demo", page, demo_schema())
    assert failure is not None
    assert failure.kind is FailureKind.SCHEMA_MISMATCH
    assert failure.missing_fields == ["title"]


def test_detect_blocked_is_not_healable() -> None:
    failure = detect_failure(
        "demo", demo_page(), demo_schema(), status_code=403)
    assert failure is not None
    assert failure.kind is FailureKind.BLOCKED
    assert failure.healable is False


def test_detect_server_error_is_not_healable() -> None:
    failure = detect_failure(
        "demo", demo_page(), demo_schema(), status_code=503)
    assert failure is not None
    assert failure.kind is FailureKind.UNKNOWN
    assert failure.healable is False


def test_detect_selector_error_message() -> None:
    failure = detect_failure(
        "demo", demo_page(), demo_schema(),
        error=RuntimeError("selector not found: div.card"))
    assert failure is not None
    assert failure.kind is FailureKind.SELECTOR_MISSING


# -------------------------------------------------------------------- validate

def test_validate_accepts_three_matching_pages() -> None:
    schema = demo_schema().with_fields(
        {
            "title": FieldSelector("h3.headline"),
            "link": FieldSelector("a", attr="href"),
            "snippet": FieldSelector("p.summary"),
        },
        container="div.result-tile",
    )
    report = validate_schema(
        schema, [HealSample(html=broken_page()) for _ in range(3)])
    assert report.passed is True
    assert report.pass_rate == 1.0
    assert report.passed_pages == 3


def test_validate_rejects_below_threshold() -> None:
    schema = demo_schema().with_fields(
        {
            "title": FieldSelector("h3.headline"),
            "link": FieldSelector("a", attr="href"),
            "snippet": FieldSelector("p.summary"),
        },
        container="div.result-tile",
    )
    samples = [HealSample(html=broken_page()), HealSample(html=demo_page()),
               HealSample(html=demo_page())]
    report = validate_schema(schema, samples)
    assert report.passed is False
    assert report.pass_rate == pytest.approx(1 / 3, abs=1e-4)
    assert len(report.failures) == 2


def test_validate_without_samples_fails() -> None:
    report = validate_schema(demo_schema(), [])
    assert report.passed is False
    assert report.pages == 0


# ---------------------------------------------------------------------- repair

def test_heuristic_repair_renamed_classes() -> None:
    candidate = heuristic_repair(
        demo_schema(), broken_page(),
        detect_failure("demo", broken_page(), demo_schema()))
    assert candidate.source == "heuristic"
    assert candidate.schema.container == "div.result-tile"
    assert candidate.schema.fields["title"].selector == "h3.headline"
    assert candidate.schema.fields["snippet"].selector == "p.summary"
    assert candidate.schema.fields["link"].selector == "a"
    assert candidate.schema.version == 2
    assert set(candidate.changed_fields) == {"container", "title", "snippet"}
    records = extract_records(broken_page(), candidate.schema)
    assert records[0]["title"] == "Result 0"


def test_heuristic_keeps_working_selectors() -> None:
    candidate = heuristic_repair(demo_schema(), demo_page())
    assert candidate.changed_fields == []
    assert candidate.schema.selectors == demo_schema().selectors


class FakeLLM:
    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.available = True
        self.calls: List[Any] = []

    async def complete(self, messages: List[dict], *, system: Optional[str] = None) -> str:
        self.calls.append(messages)
        return self.answer


async def test_repair_uses_llm_answer() -> None:
    answer = json.dumps({
        "container": "div.result-tile",
        "fields": {
            "title": {"selector": "h3.headline", "attr": "text", "many": False},
            "link": {"selector": "a", "attr": "href", "many": False},
            "snippet": {"selector": "p.summary", "attr": "text", "many": False},
        },
    })
    llm = FakeLLM(answer)
    candidate = await repair_schema(demo_schema(), broken_page(), llm=llm)
    assert candidate.source == "llm"
    assert candidate.schema.container == "div.result-tile"
    assert candidate.schema.fields["snippet"].selector == "p.summary"
    assert len(llm.calls) == 1


async def test_repair_falls_back_when_llm_is_unusable() -> None:
    candidate = await repair_schema(
        demo_schema(), broken_page(), llm=FakeLLM("I cannot help with that"))
    assert candidate.source == "heuristic"
    assert candidate.schema.container == "div.result-tile"


# ----------------------------------------------------------------------- store

async def test_store_roundtrip(heal_db: Database) -> None:
    store = HealStore(heal_db)
    await store.verify_schema()
    await store.save_schema(demo_schema())
    current = await store.current("demo")
    assert current is not None
    assert current.version == 1
    assert [schema.name for schema in await store.all_schemas()] == ["demo"]


async def test_store_records_patch_history(heal_db: Database) -> None:
    store = HealStore(heal_db)
    before = demo_schema()
    after = before.with_fields(
        {**before.fields, "title": FieldSelector("h3.headline")})

    record = HealPatch(
        id=new_patch_id(), scraper="demo", status=HealStatus.APPLIED,
        before=before, after=after, diff=schema_diff(before, after),
        pass_rate=1.0, sample_count=3, source="heuristic",
        created_at=10.0,
    )
    await store.record_patch(record)
    history = await store.history("demo")
    assert len(history) == 1
    assert history[0].after.fields["title"].selector == "h3.headline"


async def test_store_prunes_old_samples(heal_db: Database) -> None:
    store = HealStore(heal_db)
    for index in range(5):
        await store.add_sample("demo", f"<p>{index}</p>", url=f"u{index}",
                               max_samples=3)
    samples = await store.samples("demo")
    assert len(samples) == 3
    assert samples[0].url == "u4"


# --------------------------------------------------------------------- manager

async def test_manager_heals_after_layout_change(
    manager: HealManager, heal_db: Database,
) -> None:
    for index in range(3):
        await manager.store.add_sample(
            "demo", broken_page(), url=f"https://demo.test/{index}")

    outcome = await manager.observe(
        "demo", broken_page(rows=3), url="https://demo.test/3")

    assert outcome.status == "applied"
    assert outcome.changed is True
    assert outcome.failure is not None
    assert outcome.failure.kind is FailureKind.LAYOUT_SHIFT
    assert outcome.report is not None and outcome.report.pass_rate == 1.0
    assert outcome.schema is not None
    assert outcome.schema.container == "div.result-tile"
    assert manager.registry.get("demo").version == 2
    stored = await manager.store.current("demo")
    assert stored is not None and stored.version == 2

    history = await manager.history("demo")
    assert history[0].status is HealStatus.APPLIED
    assert "result-card" in history[0].diff
    assert "result-tile" in history[0].diff


async def test_manager_detects_within_one_cycle(manager: HealManager) -> None:
    outcome = await manager.observe("demo", broken_page())
    assert outcome.failure is not None
    assert outcome.failure.kind is FailureKind.LAYOUT_SHIFT
    # One page is not enough evidence to accept a repair.
    assert outcome.status == "fallback"
    assert outcome.patch is not None and outcome.patch.review_required
    assert manager.registry.get("demo").version == 1


async def test_manager_keeps_previous_schema_when_validation_fails(
    manager: HealManager,
) -> None:
    for index in range(3):
        await manager.store.add_sample("demo", demo_page(), url=f"old/{index}")

    outcome = await manager.observe("demo", broken_page())

    assert outcome.status == "fallback"
    assert outcome.patch is not None
    assert outcome.patch.review_required is True
    assert outcome.patch.pass_rate == pytest.approx(1 / 3, abs=1e-4)
    assert outcome.patch.pass_rate < manager.config.min_pass_rate
    assert manager.registry.get("demo").version == 1
    assert await manager.store.current("demo") is None


async def test_manager_skips_unknown_scraper(manager: HealManager) -> None:
    outcome = await manager.observe("nope", demo_page())
    assert outcome.status == "skipped"
    assert "no schema" in outcome.message


async def test_manager_skips_without_samples(heal_db: Database) -> None:
    healer = HealManager(heal_db, config=heal_config())
    await healer.prepare()
    healer.register(demo_schema())
    outcome = await healer.observe("demo", broken_page())
    assert outcome.status == "fallback"
    assert "sample pages" in outcome.message


async def test_manager_disabled_skips(heal_db: Database) -> None:
    healer = HealManager(heal_db, config=heal_config(enabled=False))
    await healer.prepare()
    healer.register(demo_schema())
    outcome = await healer.observe("demo", broken_page())
    assert outcome.status == "skipped"


async def test_manager_dry_run_does_not_apply(manager: HealManager) -> None:
    for index in range(3):
        await manager.store.add_sample(
            "demo", broken_page(), url=f"https://demo.test/{index}")
    outcome = await manager.observe("demo", broken_page(), dry_run=True)
    assert outcome.status == "dry_run"
    assert outcome.schema is not None
    assert manager.registry.get("demo").version == 1
    assert await manager.history("demo") == []


async def test_manager_heal_all(heal_db: Database) -> None:
    healer = HealManager(heal_db, config=heal_config())
    await healer.prepare()
    for name in ("alpha", "beta"):
        healer.register(demo_schema(name))
        for index in range(3):
            await healer.store.add_sample(
                name, broken_page(), url=f"https://{name}.test/{index}")
    outcomes = await healer.heal_all()
    assert {outcome.scraper for outcome in outcomes} == {"alpha", "beta"}
    assert all(outcome.status == "applied" for outcome in outcomes)


async def test_manager_heal_uses_captured_samples(manager: HealManager) -> None:
    for index in range(3):
        await manager.store.add_sample(
            "demo", broken_page(), url=f"https://demo.test/{index}")
    outcome = await manager.heal("demo")
    assert outcome.status == "applied"


async def test_manager_heal_without_samples(manager: HealManager) -> None:
    outcome = await manager.heal("demo")
    assert outcome.status == "skipped"


# ----------------------------------------------------------------- integration

async def test_healable_extractor_hot_patches(manager: HealManager) -> None:
    for index in range(3):
        await manager.store.add_sample(
            "demo", broken_page(), url=f"https://demo.test/{index}")

    extractor = HealableExtractor(
        demo_schema(), lambda url: _async(broken_page()), healer=manager)
    records = await extractor.scrape("https://demo.test/3")

    assert extractor.schema.container == "div.result-tile"
    assert records[0]["title"] == "Result 0"


async def _async(value: str) -> str:
    return value


# ---------------------------------------------------------------------- config

def test_config_defaults_and_clamps() -> None:
    config = heal_config(min_pass_rate=2.0, min_samples=0, max_samples=1000)
    assert config.min_pass_rate == 1.0
    assert config.min_samples == 1
    assert config.max_samples == 100


def test_config_reads_string_booleans() -> None:
    config = HealConfig.from_settings(
        {"heal": {"enabled": "false", "use_llm": "yes"}})
    assert config.enabled is False
    assert config.use_llm is True


def test_config_rejects_non_numeric() -> None:
    with pytest.raises(HealConfigError):
        HealConfig.from_settings({"heal": {"min_pass_rate": "high"}})


def test_build_heal_manager_honours_disabled(heal_db: Database) -> None:
    assert build_heal_manager(
        {"heal": {"enabled": False}}, heal_db) is None


def test_build_heal_manager_registers_builtins(heal_db: Database) -> None:
    healer = build_heal_manager({"heal": {"use_llm": False}}, heal_db)
    assert healer is not None
    assert "google" in healer.registry.names()


def test_build_heal_manager_survives_bad_config(heal_db: Database) -> None:
    assert build_heal_manager({"heal": "not-a-mapping"}, heal_db) is None


# ------------------------------------------------------------------------- cli

def _seed(db_path: Any) -> None:
    async def seed() -> None:
        database = Database(str(db_path))
        await database.connect()
        try:
            store = HealStore(database)
            await store.verify_schema()
            await store.save_schema(demo_schema())
            for index in range(4):
                await store.add_sample(
                    "demo", broken_page(), url=f"https://demo.test/{index}")
        finally:
            await database.close()

    asyncio.run(seed())


def test_cli_heal_all_and_history(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "cli-heal.db"
    _seed(db_path)
    monkeypatch.setenv("JIRO_DB__PATH", str(db_path))
    monkeypatch.setenv("JIRO_CONFIG", str(tmp_path / "missing.yaml"))
    monkeypatch.setenv("JIRO_HEAL__USE_LLM", "false")

    runner = CliRunner()
    healed = runner.invoke(app, ["heal", "--all", "--json"])
    assert healed.exit_code == 0, healed.output
    assert '"demo"' in healed.output
    assert '"applied"' in healed.output

    history = runner.invoke(app, ["logs", "--heal"])
    assert history.exit_code == 0, history.output
    assert "demo" in history.output
    assert "result-tile" in history.output
