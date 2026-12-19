"""``jiro bench``: the standard 100-query benchmark.

Public numbers are produced by this harness and stored under ``benchmarks/``.
It does not fabricate latency or accuracy; a synthetic run is labelled as such.
"""

from jiro._lazy import lazy_exports

_RUNNER = "jiro.bench.runner"

lazy_exports(globals(), {
    "standard_queries": "jiro.bench.queries",
    "BenchReport": _RUNNER,
    "HttpBenchClient": _RUNNER,
    "SyntheticClient": _RUNNER,
    "percentile": _RUNNER,
    "run_benchmark": _RUNNER,
    "write_json": _RUNNER,
})

__all__ = [
    "BenchReport",
    "HttpBenchClient",
    "SyntheticClient",
    "percentile",
    "run_benchmark",
    "standard_queries",
    "write_json",
]
