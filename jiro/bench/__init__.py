"""``jiro bench``: the standard 100-query benchmark.

Public numbers are produced by this harness and stored under ``benchmarks/``.
It does not fabricate latency or accuracy; a synthetic run is labelled as such.
"""

from typing import TYPE_CHECKING

from jiro._lazy import lazy_exports

if TYPE_CHECKING:
    from jiro.bench.queries import standard_queries
    from jiro.bench.runner import (
        BenchReport,
        HttpBenchClient,
        SyntheticClient,
        collect_environment,
        percentile,
        run_benchmark,
        write_json,
    )
    from jiro.bench.summary import (
        render_markdown,
        render_metrics_table,
        summarize_report,
    )

_RUNNER = "jiro.bench.runner"

lazy_exports(globals(), {
    "standard_queries": "jiro.bench.queries",
    "BenchReport": _RUNNER,
    "HttpBenchClient": _RUNNER,
    "SyntheticClient": _RUNNER,
    "collect_environment": _RUNNER,
    "percentile": _RUNNER,
    "run_benchmark": _RUNNER,
    "write_json": _RUNNER,
    "render_markdown": "jiro.bench.summary",
    "render_metrics_table": "jiro.bench.summary",
    "summarize_report": "jiro.bench.summary",
})

__all__ = [
    "BenchReport",
    "HttpBenchClient",
    "SyntheticClient",
    "collect_environment",
    "percentile",
    "render_markdown",
    "render_metrics_table",
    "run_benchmark",
    "standard_queries",
    "summarize_report",
    "write_json",
]
