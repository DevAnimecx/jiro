"""Tests for ``jiro bench``: the standard query set and the runner."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest
from typer.testing import CliRunner

from jiro.bench.cli import bench_app
from jiro.bench.queries import standard_queries
from jiro.bench.runner import (
    BenchReport,
    QueryOutcome,
    SyntheticClient,
    percentile,
    run_benchmark,
    write_json,
)


class TestQuerySet:
    def test_has_one_hundred_unique_queries(self) -> None:
        rows = standard_queries()
        assert len(rows) == 100
        assert len({row["id"] for row in rows}) == 100
        assert all(row["q"].strip() for row in rows)

    def test_limit_slices_from_the_front(self) -> None:
        assert len(standard_queries(limit=5)) == 5
        assert standard_queries(limit=0) == []
        assert standard_queries(limit=10_000) == standard_queries()

    def test_every_query_has_an_expected_domain(self) -> None:
        assert all("expect" in row for row in standard_queries())


class TestPercentile:
    def test_empty_is_zero(self) -> None:
        assert percentile([], 95) == 0.0

    def test_single_value(self) -> None:
        assert percentile([42.0], 50) == 42.0
        assert percentile([42.0], 99) == 42.0

    def test_monotonic(self) -> None:
        values = list(range(1, 101))
        assert percentile(values, 50) <= percentile(values, 95) <= percentile(values, 99)

    def test_nearest_rank(self) -> None:
        assert percentile([10, 20, 30, 40], 50) == 20
        assert percentile([10, 20, 30, 40], 100) == 40


class TestRunner:
    async def test_two_passes_mark_second_pass_as_cached(self) -> None:
        client = SyntheticClient()
        queries = standard_queries(limit=4)
        report = await run_benchmark(client, queries, concurrency=2, passes=2)
        assert len(report.outcomes) == 8
        assert report.errors == 0
        assert report.cache_hit_rate == 1.0
        assert report.backend == "synthetic"

    async def test_synthetic_run_reports_no_accuracy(self) -> None:
        report = await run_benchmark(
            SyntheticClient(), standard_queries(limit=2), passes=1)
        assert report.accuracy is None

    async def test_failures_are_recorded_not_raised(self) -> None:
        class Broken:
            backend = "broken"

            async def search(self, q: str, *, fresh: bool) -> Dict[str, Any]:
                raise RuntimeError("upstream exploded")

            async def close(self) -> None:
                return None

        report = await run_benchmark(Broken(), standard_queries(limit=2), passes=1)
        assert report.errors == 2
        assert all(not outcome.ok for outcome in report.outcomes)
        assert "upstream exploded" in report.outcomes[0].error

    async def test_pass_one_is_always_fresh(self) -> None:
        seen: List[bool] = []

        class Recorder:
            backend = "recorder"

            async def search(self, q: str, *, fresh: bool) -> Dict[str, Any]:
                seen.append(fresh)
                return {"search_metadata": {"cached": not fresh}, "organic_results": []}

            async def close(self) -> None:
                return None

        await run_benchmark(Recorder(), standard_queries(limit=3), passes=2)
        assert seen[:3] == [True, True, True]
        assert seen[3:] == [False, False, False]


class TestReport:
    def test_to_dict_is_json_serialisable(self) -> None:
        report = BenchReport(
            backend="synthetic",
            queries=1,
            concurrency=1,
            passes=1,
            outcomes=[QueryOutcome(id="1:1", q="x", latency_ms=1.5, ok=True)],
            started_at="2026-01-01T00:00:00+00:00",
            elapsed_s=0.01,
        )
        payload = report.to_dict()
        assert payload["schema_version"] == 1
        assert payload["latency_ms"]["p95"] == 1.5
        json.dumps(payload)

    def test_write_json_round_trips(self, tmp_path: Path) -> None:
        report = BenchReport(
            backend="synthetic", queries=1, concurrency=1, passes=1,
            outcomes=[], started_at="2026-01-01T00:00:00+00:00", elapsed_s=0.0)
        path = tmp_path / "report.json"
        write_json(report, str(path))
        assert json.loads(path.read_text(encoding="utf-8"))["backend"] == "synthetic"


class TestCli:
    def test_offline_run_writes_report(self, tmp_path: Path) -> None:
        out = tmp_path / "bench.json"
        result = CliRunner().invoke(
            bench_app, ["--offline", "--limit", "3", "--passes", "1", "--out", str(out)])
        assert result.exit_code == 0, result.output
        assert out.exists()
        payload = json.loads(out.read_text(encoding="utf-8"))
        assert payload["backend"] == "synthetic"
        assert payload["queries"] == 3

    def test_json_flag_prints_json(self, tmp_path: Path) -> None:
        result = CliRunner().invoke(
            bench_app, ["--offline", "--limit", "2", "--passes", "1", "--json"])
        assert result.exit_code == 0, result.output
        assert '"backend"' in result.output

    def test_zero_queries_is_rejected(self) -> None:
        result = CliRunner().invoke(bench_app, ["--offline", "--limit", "0"])
        assert result.exit_code != 0

    def test_failures_exit_nonzero_unless_allowed(self, monkeypatch) -> None:
        async def boom(*args: Any, **kwargs: Any) -> BenchReport:
            return BenchReport(
                backend="http", queries=1, concurrency=1, passes=1,
                outcomes=[QueryOutcome(id="1:1", q="x", latency_ms=1.0, ok=False,
                                       error="nope")],
                started_at="2026-01-01T00:00:00+00:00", elapsed_s=0.0)

        monkeypatch.setattr("jiro.bench.cli.run_benchmark", boom)
        runner = CliRunner()
        strict = runner.invoke(bench_app, ["--limit", "1", "--passes", "1"])
        assert strict.exit_code == 1
        lax = runner.invoke(
            bench_app, ["--limit", "1", "--passes", "1", "--allow-errors"])
        assert lax.exit_code == 0


@pytest.mark.parametrize("limit", [1, 100])
def test_query_ids_are_strings(limit: int) -> None:
    assert all(isinstance(row["id"], str) for row in standard_queries(limit=limit))
