# Benchmarks

Jiro ships its benchmark so you can disagree with it.

## The standard 100-query run

```bash
pip install jirosearch
jiro serve &
jiro bench
```

```text
        Jiro benchmark
┌────────────────┬───────────┐
│ Metric         │     Value │
├────────────────┼───────────┤
│ Backend        │      http │
│ Queries        │       100 │
│ Passes         │         2 │
│ Concurrency    │         4 │
│ Requests       │       200 │
│ Errors         │         0 │
│ p50            │    412.0 ms│
│ p95            │   1180.0 ms│
│ p99            │   2410.0 ms│
│ Cache hit rate │     98.0% │
│ Avg citations  │       5.0 │
│ Accuracy       │     74.0% │
│ Cost           │     $0.00 │
│ Elapsed        │     96.0 s│
└────────────────┴───────────┘
```

The numbers above are an example of the shape, not a published result. Real
numbers depend on your engine set, your network and the day. Run it, keep the
JSON, quote that.

## What each column means

| Column | Definition |
|--------|------------|
| p50 / p95 / p99 | Latency over successful requests, nearest-rank percentile |
| Cache hit rate | Share of pass-2 requests served from the SQLite cache |
| Avg citations | Mean number of result URLs returned per successful query |
| Accuracy | Share of queries where the expected domain appeared in the top 5 |
| Errors | Requests that raised or returned non-2xx |
| Cost | `$0.00`: self-hosted, no per-query billing |

Pass 1 sends `fresh=true` so engine latency is not hidden by a warm cache.
Pass 2 measures reuse. Mixing the two would produce a flattering, meaningless
p50.

## Offline mode

`jiro bench --offline` uses a fake client. It measures the harness (scheduling,
percentiles, report writing) and is labelled `backend: synthetic` in every
output. It is useful in CI and useless as a latency claim.

## Files

- `benchmarks/standard/queries.json`: the 100 queries, published.
- `benchmarks/standard/README.md`: protocol and honest limits.
- `benchmarks/standard/comparison.md`: how to run Crawl4AI and Firecrawl on the
  same set, and why this repo does not publish a fabricated row for them.
- `benchmarks/run.py`, `benchmarks/claims.yaml`: research-quality gates.

## Overhead gates

`tests/test_performance.py` bounds Jiro's own overhead with the network removed:
cache hits p95 < 50 ms, 100 concurrent searches p99 < 10 s, fetched-page
overhead p95 < 2 s. Those run in CI on every PR; see `docs/performance.md`.
