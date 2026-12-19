"""Deterministic summariser for ``jiro bench`` raw JSON reports.

The raw report is the evidence; this module only derives the same metrics from
its per-request outcomes, checks that they agree with the stored top-level
numbers, and renders a stable Markdown summary. It never reads the clock, the
network or the environment.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence


class BenchmarkSummaryError(ValueError):
    """Raised when a raw report is incomplete or internally inconsistent."""


def _percentile(values: Sequence[float], pct: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = max(0, min(len(ordered) - 1,
                       int(round((pct / 100) * len(ordered) + 0.5)) - 1))
    return ordered[index]


def _require(data: Dict[str, Any], key: str) -> Any:
    if key not in data:
        raise BenchmarkSummaryError(f"raw report is missing {key!r}")
    return data[key]


def summarize_report(data: Dict[str, Any]) -> Dict[str, Any]:
    """Recompute metrics from raw outcomes and verify the stored values."""
    if not isinstance(data, dict):
        raise BenchmarkSummaryError("raw report must be a JSON object")
    if data.get("schema_version") != 1:
        raise BenchmarkSummaryError(
            f"unsupported schema_version {data.get('schema_version')!r}")
    backend = str(_require(data, "backend"))
    if not backend:
        raise BenchmarkSummaryError("backend is empty")
    queries = int(_require(data, "queries"))
    passes = int(_require(data, "passes"))
    concurrency = int(_require(data, "concurrency"))
    elapsed_s = float(_require(data, "elapsed_s"))
    cost_usd = float(_require(data, "cost_usd"))
    started_at = str(_require(data, "started_at"))
    stored_latency = _require(data, "latency_ms")
    if not isinstance(stored_latency, dict):
        raise BenchmarkSummaryError("latency_ms must be an object")
    outcomes = _require(data, "outcomes")
    if not isinstance(outcomes, list):
        raise BenchmarkSummaryError("outcomes must be a list")
    if queries < 1 or passes < 1 or concurrency < 1:
        raise BenchmarkSummaryError("queries, passes and concurrency must be >= 1")
    if len(outcomes) != queries * passes:
        raise BenchmarkSummaryError(
            f"outcomes={len(outcomes)} does not equal queries*passes="
            f"{queries * passes}")

    ids: List[str] = []
    ok: List[Dict[str, Any]] = []
    for outcome in outcomes:
        if not isinstance(outcome, dict):
            raise BenchmarkSummaryError("every outcome must be an object")
        if not isinstance(outcome.get("ok"), bool):
            raise BenchmarkSummaryError("outcome.ok must be boolean")
        try:
            float(outcome["latency_ms"])
        except (KeyError, TypeError, ValueError) as exc:
            raise BenchmarkSummaryError("outcome.latency_ms must be numeric") from exc
        ids.append(str(outcome.get("id", "")))
        if outcome["ok"]:
            ok.append(outcome)
    if len(set(ids)) != len(ids) or any(not item for item in ids):
        raise BenchmarkSummaryError("outcome ids must be present and unique")

    latencies = [float(item["latency_ms"]) for item in ok]
    p50 = round(_percentile(latencies, 50), 2)
    p95 = round(_percentile(latencies, 95), 2)
    p99 = round(_percentile(latencies, 99), 2)
    for key, computed in (("p50", p50), ("p95", p95), ("p99", p99)):
        if key not in stored_latency:
            raise BenchmarkSummaryError(f"latency_ms.{key} is missing")
        if round(float(stored_latency[key]), 2) != computed:
            raise BenchmarkSummaryError(
                f"latency_ms.{key}={stored_latency[key]} != recomputed {computed}")

    pass_two = [item for item in outcomes if str(item.get("id", "")).endswith(":2")]
    cache_hit_rate = round(
        (sum(1 for item in pass_two if item.get("cached")) / len(pass_two))
        if pass_two else 0.0,
        3,
    )
    stored_cache = round(float(_require(data, "cache_hit_rate")), 3)
    if stored_cache != cache_hit_rate:
        raise BenchmarkSummaryError(
            f"cache_hit_rate={stored_cache} != recomputed {cache_hit_rate}")

    avg_citations = round(
        (sum(len(item.get("urls") or []) for item in ok) / len(ok)) if ok else 0.0,
        2,
    )
    stored_citations = round(float(_require(data, "avg_citations")), 2)
    if stored_citations != avg_citations:
        raise BenchmarkSummaryError(
            f"avg_citations={stored_citations} != recomputed {avg_citations}")

    checked = [item for item in outcomes if item.get("accuracy") is not None]
    accuracy: Optional[float] = None
    if checked:
        accuracy = round(sum(1 for item in checked if item.get("accuracy")) / len(checked), 3)
    stored_accuracy = data.get("accuracy")
    if accuracy is None:
        if stored_accuracy is not None:
            raise BenchmarkSummaryError("accuracy stored but no outcomes were scored")
    elif stored_accuracy is None or round(float(stored_accuracy), 3) != accuracy:
        raise BenchmarkSummaryError(
            f"accuracy={stored_accuracy!r} != recomputed {accuracy!r}")

    errors = sum(1 for item in outcomes if not item["ok"])
    if int(_require(data, "errors")) != errors:
        raise BenchmarkSummaryError(
            f"errors={data.get('errors')} != recomputed {errors}")

    errors_by_type: Dict[str, int] = {}
    for item in outcomes:
        if not item["ok"]:
            kind = str(item.get("error_type") or "unknown")
            errors_by_type[kind] = errors_by_type.get(kind, 0) + 1
    served_engines: Dict[str, int] = {}
    for item in ok:
        engine = str(item.get("engine") or "unknown")
        served_engines[engine] = served_engines.get(engine, 0) + 1

    env = data.get("environment") if isinstance(data.get("environment"), dict) else {}
    query_set = data.get("query_set") if isinstance(data.get("query_set"), dict) else {}
    no_scores = [item for item in outcomes if item.get("accuracy") is None]
    return {
        "schema_version": 1,
        "source": {
            "backend": backend,
            "started_at": started_at,
            "elapsed_s": round(elapsed_s, 3),
            "queries": queries,
            "passes": passes,
            "concurrency": concurrency,
            "engine": str(data.get("engine") or ""),
            "num": data.get("num"),
            "base_url": str(data.get("base_url") or ""),
        },
        "environment": dict(env),
        "query_set": dict(query_set),
        "metrics": {
            "requests": len(outcomes),
            "successful": len(ok),
            "errors": errors,
            "latency_ms": {"p50": p50, "p95": p95, "p99": p99},
            "cache_hit_rate": cache_hit_rate,
            "avg_citations": avg_citations,
            "accuracy": accuracy,
            "accuracy_scored": len(checked),
            "accuracy_unscored": len(no_scores),
            "cost_usd": round(cost_usd, 6),
            "elapsed_s": round(elapsed_s, 3),
        },
        "errors_by_type": dict(sorted(errors_by_type.items())),
        "served_engines": dict(sorted(served_engines.items())),
    }


def _fmt_accuracy(value: Optional[float]) -> str:
    if value is None:
        return "n/a"
    return f"{value:.1%}"


def render_metrics_table(summary: Dict[str, Any]) -> str:
    """Canonical metrics table shared by the summary file and public docs."""
    source = summary["source"]
    metrics = summary["metrics"]
    rows = [
        ("Backend", source["backend"]),
        ("Queries", str(source["queries"])),
        ("Passes", str(source["passes"])),
        ("Concurrency", str(source["concurrency"])),
        ("Requests", str(metrics["requests"])),
        ("Errors", str(metrics["errors"])),
        ("p50", f"{metrics['latency_ms']['p50']:.1f} ms"),
        ("p95", f"{metrics['latency_ms']['p95']:.1f} ms"),
        ("p99", f"{metrics['latency_ms']['p99']:.1f} ms"),
        ("Cache hit rate", f"{metrics['cache_hit_rate']:.1%}"),
        ("Avg citations", f"{metrics['avg_citations']:.1f}"),
        ("Accuracy", _fmt_accuracy(metrics["accuracy"])),
        ("Cost", f"${metrics['cost_usd']:.2f}"),
        ("Elapsed", f"{metrics['elapsed_s']:.1f} s"),
    ]
    lines = ["| Metric | Value |", "|--------|-------|"]
    lines.extend(f"| {name} | {value} |" for name, value in rows)
    return "\n".join(lines)


def _count_table(title: str, counts: Dict[str, int]) -> List[str]:
    lines = [f"## {title}", "", "| Name | Count |", "|------|-------|"]
    ordered = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    lines.extend(f"| {name} | {count} |" for name, count in ordered)
    return lines


def render_markdown(summary: Dict[str, Any]) -> str:
    """Render a deterministic Markdown summary (no timestamps added)."""
    source = summary["source"]
    env = summary.get("environment") or {}
    query_set = summary.get("query_set") or {}
    metrics = summary["metrics"]
    lines = [
        "# Jiro benchmark summary",
        "",
        render_metrics_table(summary),
        "",
        "## Provenance",
        "",
        f"- Started: `{source['started_at']}`",
        f"- Jiro: `{env.get('version', 'unknown')}` "
        f"(commit `{env.get('commit', 'unknown')}`, "
        f"git_dirty={env.get('git_dirty')})",
        f"- Host: Python `{env.get('python', 'unknown')}`, "
        f"`{env.get('platform', 'unknown')}`",
        f"- Configuration: engine `{source.get('engine') or 'unknown'}`, "
        f"num={source.get('num')}, concurrency={source['concurrency']}, "
        f"passes={source['passes']}",
    ]
    if query_set.get("sha256"):
        lines.append(
            f"- Query set: `{query_set['sha256']}` ({query_set.get('count', '?')} queries)")
    if source["backend"] == "synthetic":
        lines.extend([
            "",
            "**Synthetic harness run — not web latency or search accuracy.**",
        ])
    lines.append("")
    if summary.get("errors_by_type"):
        lines.extend(_count_table("Errors by type", summary["errors_by_type"]))
        lines.append("")
    lines.extend(_count_table("Served engines (successful requests)", summary.get("served_engines") or {"none": 0}))
    accuracy_note = (
        "- Accuracy is the share of successful requests where the expected domain "
        "appeared in the top 5 URLs. It is a domain-match signal, not a human or "
        "LLM relevance score."
    )
    cost_note = (
        "- Cost is `$0.00` for Jiro itself; the operator pays for infrastructure "
        "and any optional proxies."
    )
    network_note = (
        "- This is one measured run on one network and date; rerun `jiro bench` "
        "before quoting it elsewhere."
    )
    lines.extend([
        "",
        "## Notes",
        "",
        "- Latency percentiles use successful requests only.",
        "- Pass 1 is forced fresh; the cache hit rate is measured on pass 2.",
        accuracy_note,
        cost_note,
        f"- Accuracy was scored on {metrics['accuracy_scored']} of "
        f"{metrics['requests']} requests; unscored requests include failures.",
        network_note,
        "",
    ])
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Summarise a raw `jiro bench` JSON report deterministically.")
    parser.add_argument("raw", type=Path, help="Raw JSON report from `jiro bench --out`")
    parser.add_argument("--out", type=Path, default=None, help="Write Markdown summary")
    parser.add_argument("--json", action="store_true", help="Print summary JSON")
    parser.add_argument(
        "--check", type=Path, default=None,
        help="Fail if this Markdown file differs from the freshly rendered summary")
    args = parser.parse_args(argv)

    try:
        data = json.loads(args.raw.read_text(encoding="utf-8"))
        summary = summarize_report(data)
    except (OSError, json.JSONDecodeError, BenchmarkSummaryError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    markdown = render_markdown(summary)
    if args.check is not None:
        try:
            existing = args.check.read_text(encoding="utf-8")
        except OSError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        if existing != markdown:
            print(f"error: {args.check} is stale; re-render it from {args.raw}",
                  file=sys.stderr)
            return 1
        print(f"ok: {args.check} matches {args.raw}")
        return 0
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(markdown)
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    elif args.out is None:
        sys.stdout.write(markdown)
    return 0


__all__ = [
    "BenchmarkSummaryError",
    "main",
    "render_markdown",
    "render_metrics_table",
    "summarize_report",
]


if __name__ == "__main__":
    raise SystemExit(main())
