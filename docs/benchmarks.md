# Benchmarks

Jiro ships its benchmark so you can disagree with it.

## Published standard run

One measured run is committed as raw evidence plus a generated summary:

- Raw JSON: [`benchmarks/standard/results/2026-12-20-windows.json`](../benchmarks/standard/results/2026-12-20-windows.json)
- Generated summary: [`benchmarks/standard/results/2026-12-20-windows.md`](../benchmarks/standard/results/2026-12-20-windows.md)
- Started: `2026-12-19T19:14:41Z` (2026-12-20 00:44 IST)
- Environment: Jiro 0.6.3 at commit `fcc8dd3` (clean tree), Python 3.14.3,
  Windows 11, engine `auto`, 100 queries x 2 passes, concurrency 4, fresh
  SQLite cache.
- Reproduction: start `jiro serve` with a fresh SQLite database, then run
  `jiro bench --base-url http://127.0.0.1:8000 --out benchmarks/standard/results/2026-12-20-windows.json`.

| Metric | Value |
|--------|-------|
| Backend | http |
| Queries | 100 |
| Passes | 2 |
| Concurrency | 4 |
| Requests | 200 |
| Errors | 30 |
| p50 | 769.3 ms |
| p95 | 9588.8 ms |
| p99 | 10456.8 ms |
| Cache hit rate | 81.0% |
| Avg citations | 4.8 |
| Accuracy | 55.3% |
| Cost | $0.00 |
| Elapsed | 215.5 s |

The failures are part of the result: 30 of 200 requests returned HTTP 502 after
all engines in the fallback chain failed. Percentiles and accuracy cover the
170 successful requests only. This is one run on one network and date; it is not
a guarantee. Rerun `jiro bench`, keep the raw JSON, and quote that.

## What each column means

| Column | Definition |
|--------|------------|
| p50 / p95 / p99 | Latency over successful requests, nearest-rank percentile |
| Cache hit rate | Share of pass-2 attempts served from the SQLite cache (failed attempts stay in the denominator) |
| Avg citations | Mean number of result URLs returned per successful query |
| Accuracy | Share of successful requests where the expected domain appeared in the top 5 URLs |
| Errors | Requests that raised or returned non-2xx |
| Cost | `$0.00`: self-hosted, no per-query billing |

Pass 1 sends `fresh=true` so engine latency is not hidden by a warm cache.
Pass 2 measures reuse. Mixing the two would produce a flattering, meaningless
p50.

## Provenance, summary and dry run

`jiro bench --out raw.json` records Jiro version, short commit and dirty flag,
Python/platform, engine, `num`, query-set digest, and per-request served engine
and error type alongside outcomes. To render the deterministic summary:

```bash
python -m jiro.bench.summary raw.json --out raw.md
python -m jiro.bench.summary raw.json --check raw.md   # drift check
```

The summarizer recomputes metrics from raw outcomes and rejects a report whose
stored top-level numbers disagree. `jiro bench --dry-run` validates the run plan
and exits without sending requests. `--offline` uses a fake client; it measures
the harness (scheduling, percentiles, report writing) and is labelled
`backend: synthetic` in every output. It is useful in CI and useless as a
latency claim.

## Files

- `benchmarks/standard/queries.json`: the 100 queries, published.
- `benchmarks/standard/results/`: raw JSON artifacts and generated summaries.
- `benchmarks/standard/README.md`: protocol and honest limits.
- `benchmarks/standard/comparison.md`: reproducible protocol and reporting
  rules, and why this repo does not publish fabricated competitor rows.
- `jiro/bench/summary.py`: deterministic summarizer used for published results.
- `benchmarks/run.py`, `benchmarks/claims.yaml`: research-quality gates.

## Overhead gates

`tests/test_performance.py` bounds Jiro's own overhead with the network removed:
cache hits p95 < 50 ms, 100 concurrent searches p99 < 10 s, fetched-page
overhead p95 < 2 s. Those run in CI on every PR; see `docs/performance.md`.
