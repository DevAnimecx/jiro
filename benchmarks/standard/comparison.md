# Jiro 0.6.3 benchmark baseline

This file exists so the comparison is reproducible, not so it can be quoted out
of context. **Only the Jiro column has been measured by this repository.** Other
products' features, licenses and prices change on their own schedules, so this
file does not assert them; check each vendor's official documentation.

## What is recorded here

| Item | Jiro 0.6.3 |
|------|------------|
| Search across engines | Yes (9 engines, fallback) |
| Self-hosted | Yes (MIT) |
| Storage | SQLite file |
| Memory of past runs | Yes (episodic + semantic) |
| Watches / monitoring | Yes |
| Self-healing scrapers | Yes |
| MCP server | Yes (29 tools, 2026-07-28) |
| Agent CLI | `jiro agent "..."` |
| License | MIT |
| Cost per query | Your infrastructure |

Jiro searches, fetches, remembers and answers. Other tools may start from a URL
or focus on crawling; define the workload before comparing latencies or costs.

## Run the same queries

Jiro:

```bash
jiro serve &
jiro bench --out benchmarks/standard/jiro.json
```

Crawl4AI and Firecrawl: derive one URL list from a Jiro run over
`benchmarks/standard/queries.json` (or your own search step), run those URLs
through each product's current SDK or API, and write one JSON row per URL.
Official documentation:

- Crawl4AI: https://docs.crawl4ai.com/
- Firecrawl: https://docs.firecrawl.dev/

## Reporting rules used here

1. Publish the raw JSON report, not a summary table.
2. Say which engine set, concurrency and date produced it.
3. Never mix a fresh pass and a cached pass in the same percentile.
4. Mark synthetic runs as synthetic.
5. If a competitor was not run, write "not measured", not an estimate.

## Why there is no filled-in competitor row

Running every product requires its own SDK, credentials and current API. Shipping
invented numbers would be worse than shipping none. If you run another product on
this query set, open a PR with the raw JSON and the date; it will be added with
attribution.
