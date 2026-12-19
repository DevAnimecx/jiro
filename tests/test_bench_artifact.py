"""Truth guards for published benchmark artifacts and the docs that quote them."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

from jiro.bench.summary import (
    render_markdown,
    render_metrics_table,
    summarize_report,
)

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "benchmarks" / "standard" / "results"


def _load_artifacts() -> List[Tuple[str, Path, Dict[str, Any], Dict[str, Any]]]:
    raws = sorted(RESULTS.glob("*.json"))
    assert raws, "no published raw benchmark artifact found"
    loaded = []
    for raw_path in raws:
        raw = json.loads(raw_path.read_text(encoding="utf-8"))
        summary = summarize_report(raw)
        loaded.append((summary["source"]["started_at"], raw_path, raw, summary))
    return loaded


def test_every_artifact_has_a_matching_generated_summary() -> None:
    for _, raw_path, _, summary in _load_artifacts():
        md_path = raw_path.with_suffix(".md")
        assert md_path.exists(), f"missing generated summary {md_path.name}"
        assert md_path.read_text(encoding="utf-8") == render_markdown(summary), (
            f"{md_path.name} is stale; rerun python -m jiro.bench.summary "
            f"{raw_path.relative_to(ROOT)} --out {md_path.relative_to(ROOT)}"
        )


def test_latest_artifact_is_live_full_protocol_and_quoted_in_docs() -> None:
    artifacts = _load_artifacts()
    _, latest_path, raw, summary = max(artifacts, key=lambda item: item[0])
    source = summary["source"]
    assert source["backend"] == "http", "latest published run must be live"
    assert source["queries"] == 100
    assert source["passes"] == 2
    assert source["concurrency"] == 4
    assert source["engine"] == "auto"
    assert len(raw["outcomes"]) == source["queries"] * source["passes"]
    assert raw["environment"]["version"]
    assert raw["environment"]["commit"] != "unknown"
    assert raw["environment"]["git_dirty"] is False

    table = render_metrics_table(summary)
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    docs = (ROOT / "docs" / "benchmarks.md").read_text(encoding="utf-8")
    assert table in readme, "README.md must quote the latest artifact metrics table"
    assert table in docs, "docs/benchmarks.md must quote the latest artifact metrics table"

    raw_rel = latest_path.relative_to(ROOT).as_posix()
    md_rel = latest_path.with_suffix(".md").relative_to(ROOT).as_posix()
    assert raw_rel in readme and md_rel in readme
    assert raw_rel.split("/")[-1] in docs and md_rel.split("/")[-1] in docs
