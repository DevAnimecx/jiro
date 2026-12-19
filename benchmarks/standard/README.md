# The standard 100-query benchmark

`jiro bench` runs these 100 queries twice and reports p50/p95/p99 latency,
cache-hit rate, average citations and a domain-match accuracy signal.

```bash
pip install jirosearch
jiro serve &                       # or: jiro serve --insecure
jiro bench --base-url http://127.0.0.1:8000 --out benchmarks/standard/results/local.json
python -m jiro.bench.summary benchmarks/standard/results/local.json --out benchmarks/standard/results/local.md
```

## Protocol

| Setting | Value | Why |
|---------|-------|-----|
| Queries | `queries.json` (100) | Fixed, published, not tuned to Jiro |
| Pass 1 | `fresh=true` | A warm cache must not hide engine latency |
| Pass 2 | normal | Produces the cache-hit rate |
| Concurrency | 4 (default) | Close to one agent doing several tasks |
| Accuracy | expected domain in top 5 URLs | Ranking is not deterministic; this is a signal, not a gate |
| Cost | `$0.00` | Jiro is self-hosted; engine cost is your own infrastructure |

`queries.json` is generated from `jiro/bench/queries.py`; the two must match.
`tests/test_bench.py` fails if the published file drifts from the code, the set
digest changes, or ids collide.

## Published results

- `results/2026-12-20-windows.json`: raw run, 2026-12-20, Jiro 0.6.3
  (`fcc8dd3`), 100 queries x 2 passes, 30 HTTP 502 errors.
- `results/2026-12-20-windows.md`: deterministic summary generated from the raw
  JSON.
- `tests/test_bench_artifact.py` fails if the summary drifts from the raw
  artifact or if the README/docs stop quoting the latest published metrics.

## Honest limits

- **Search engines change.** A number from today is not a promise for next
  month. Re-run before quoting it.
- **Accuracy here is "expected domain appeared in the top 5".** It is not a
  human relevance judgement, and it is not comparable to an LLM-judged score.
- **`--offline` is synthetic.** It exercises the harness with a fake client and
  is labelled `backend: synthetic` in every report. Do not publish it as web
  latency.
- **Crawl4AI and Firecrawl are different products.** Crawl4AI is a crawler you
  self-host; Firecrawl is a hosted scraping API. See `comparison.md` for what
  can and cannot be compared.
