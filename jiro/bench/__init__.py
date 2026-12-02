"""``jiro bench``: the standard 100-query benchmark.

Public numbers are produced by this harness and stored under ``benchmarks/``.
It does not fabricate latency or accuracy; a synthetic run is labelled as such.
"""

from jiro.bench.queries import standard_queries
from jiro.bench.runner import (
    BenchReport,
    HttpBenchClient,
    SyntheticClient,
    percentile,
    run_benchmark,
    write_json,
)

__all__ = [
    "BenchReport",
    "HttpBenchClient",
    "SyntheticClient",
    "percentile",
    "run_benchmark",
    "standard_queries",
    "write_json",
]
