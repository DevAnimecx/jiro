# Performance and the container budget

Jiro is one Python process, one SQLite file, and one Alpine image. There is no
Redis, no Postgres and no browser in the default image. Those choices are what
keep the cache path short and the image small.

## Budgets

| Path | Budget | Enforced by |
|------|--------|-------------|
| Cache hit (SQLite) | p95 < 50 ms | `tests/test_performance.py::TestCacheBudget` |
| Cache hit through the orchestrator | p95 < 50 ms | `tests/test_performance.py::TestCacheBudget` |
| 100 concurrent searches | p99 < 10 s, no errors | `tests/test_performance.py::TestConcurrency` |
| Fetched page (HTTP, no JS) | p95 < 2 s | `tests/test_performance.py::TestFetchBudget` |
| Runtime image | < 500 MB | `scripts/check_image_size.py` in CI |

The first four run offline against a fake engine and a real SQLite database, so
they catch regressions in Jiro's own code rather than the weather at Google.
Real-engine latency is measured by `jiro bench` and recorded under
`benchmarks/`.

## Run the gates

```bash
python -m pytest tests/test_performance.py -q
python -m ruff check jiro
```

The image gate runs after `docker build`:

```bash
docker build -t jirosearch:0.6.0 .
python scripts/check_image_size.py --image jirosearch:0.6.0 --limit-mb 500
```

Exit code `1` means the image is over budget; `2` means Docker or the image is
missing. CI treats both as failures.

## Why the image stays small

- `python:3.11-alpine` base, wheels built in a throwaway stage, no compiler in
  the final layer.
- No Chromium, Playwright or Camoufox. Scraping is HTTP-first. If you need a
  browser, build a derived image with the `browser` extra; the default image
  does not pay for it.
- No Redis client and no Postgres driver. `CacheManager` writes to the same
  SQLite file as memory, trust and threads.
- The runtime layer installs only the built wheels and `ca-certificates` +
  `libstdc++`.

## Cache

`cache.type` is `sqlite` (default) or `memory`.

```yaml
cache:
  type: sqlite
  ttl_seconds: 3600
```

SQLite cache entries live in `db.path`, not a second file. A cache hit is one
indexed read plus JSON decoding; the benchmark gates it at 50 ms p95, and in
practice it is a small number of milliseconds.

## Proxies

Proxy rotation is BYOK and optional:

```yaml
scraping:
  proxy:
    enabled: true
    url: "http://user:pass@proxy.example:8080"
    # or a provider preset:
    # provider: brightdata
    # api_key: "..."
    # or a curated list you control:
    # list_file: ~/.jiro/proxies.txt
    rotation_strategy: round_robin   # round_robin | random | least_failures
    failure_threshold: 3
    cooldown_seconds: 120
```

`list_file` is read locally; Jiro never downloads a proxy list. After
`failure_threshold` consecutive failures an endpoint enters a cooldown and is
skipped by `next()` until `cooldown_seconds` pass or `record_success()` clears
it. `ProxyManager.check_health()` probes every endpoint once and updates the
same circuit state; `/proxy/status` reports healthy and cooling-down endpoints.

## Honest limits

- The JS/stealth scrape budget (< 8 s p95) needs a browser image and is not
  exercised by the default test suite. The default image does not ship one.
- Docker is required for the image gate. The Python gates run without it.
- Latency depends on the engine and the network; the offline gates bound Jiro's
  overhead, not upstream response time.
