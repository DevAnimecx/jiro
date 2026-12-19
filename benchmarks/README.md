# Benchmarks

Two harnesses live here:

| Path | What it measures | How to run |
|------|------------------|------------|
| `standard/` | The public 100-query benchmark: latency, cache hits, citations, domain accuracy | `jiro bench` |
| `run.py` + `workloads/` | Research-quality gates on a small workload (claims, citations, evidence) | `python benchmarks/run.py` |

## `jiro bench`

```bash
jiro serve &
jiro bench                                   # 100 queries, 2 passes, table
jiro bench --json --out report.json          # machine-readable raw report
jiro bench --limit 10 --passes 1             # quick smoke
jiro bench --dry-run --limit 5 --json        # print the plan; no requests sent
jiro bench --offline                         # harness only, labelled synthetic
python -m jiro.bench.summary report.json --out report.md
```

Columns: p50, p95, p99, cache hit rate, average citations, accuracy (expected
domain in the top 5 URLs), cost and errors. Exit code is `1` if any request
failed, unless you pass `--allow-errors`; the raw report is still written.

Raw reports include version, short commit, Python/platform, engine, `num`,
query-set digest, served engine per request and error type. The deterministic
summarizer recomputes metrics from raw outcomes and rejects inconsistent stored
numbers. Published results and their generated summaries live in
`standard/results/`; see `docs/benchmarks.md` for the latest measured run and
its failures.

Pass 1 forces `fresh=true`; pass 2 reuses the cache. Percentiles are computed
over successful requests only, and the cache-hit rate is measured on pass 2.

The query set is published at `standard/queries.json` and generated from
`jiro/bench/queries.py`; tests guard both the mirror and a fixed digest. See
`standard/README.md` for the protocol and `standard/comparison.md` for why there
is no invented Crawl4AI/Firecrawl row.

## Research quality gates

`benchmarks/run.py` drives a fixed research workload and checks the claims in
`claims.yaml` against the evidence packets the graph produces:

```bash
python benchmarks/run.py --workload workloads/research_5q_10src.json
python benchmarks/quality_gate.py
```

These gates are about correctness (did the answer cite a source that supports
it), not speed. They are slower and need network access.

## What not to do

- Do not compare a cached Jiro pass to a cold competitor run.
- Do not quote an `--offline` report as web latency.
- Do not compare Jiro's search+fetch to a fetch-only tool and call it a win.
