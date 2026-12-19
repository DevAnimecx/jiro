# Jiro Roadmap

Jiro is MIT and self-hosted only. There is no cloud edition, no credit system
and no license server. Every feature listed here ships in the same package that
`pip install jirosearch` gives you.

## Where the project is (0.6.3)

| Area | Status |
|------|--------|
| Search | 9 built-in engines, fallback and substitution reporting |
| Social | 12 platforms, normalized output |
| Scraping | HTTP first, structured extraction, caching |
| Agent surface | 29 MCP tools, 16 client setup targets, 132 HTTP routes, Code Mode stubs |
| Receipts (0.6.3) | `POST /ask`, `POST /verify`, claim-level quote spans, hashed snapshots, refusals |
| Collections (0.6.3) | Private local collections over SQLite FTS5/BM25, registered roots, text/URL ingestion |
| Provenance (0.6.3) | Hash-chained ledger, per-packet bundles, JSONL/A12 export, audit packs, `/workbench` |
| Research | Query graph, web-as-database queries, evidence packets, trust graph, durable task runtime |
| Agent CLI | `jiro agent`: one command, cited comparison table, saved report, memory cache |
| Context | `POST /context` with token budgets, freshness and domain filters |
| Ops | Per-engine health, demoting breaker, scheduled canary, audit log |
| Deployment | Alpine non-root image, < 500 MB gate, one SQLite file, no Redis/Postgres |
| Measurement | `jiro bench`: 100 published queries, p50/p95/p99, cache hits, citations |
| Measurement | `examples/aeo_visibility.py` for AEO/GEO share-of-voice sweeps |

## Shipped in 0.5.x

- Removed the cloud, billing, licensing and tenant surface.
- Added per-engine success rates on `/health` and `/health/engines`.
- Added `jiro connect` for 16 MCP clients, with backup and rollback.
- Added `POST /context` and the `get_context` MCP tool.
- Fixed `/search` filters, cache identity and the parallel merge bug.
- Made fresh installs start (auth off on loopback) and added admin bootstrap.
- Added a multi-arch container build, CI matrix, CodeQL and Scorecard.

## Next

- **0.6: visibility toolkit.** Turn the AEO/GEO example into a first-class
  workflow: saved query sets, scheduled sweeps, citation diffs between runs,
  CSV/JSON export, and an MCP tool that returns a visibility report.
- **0.6: benchmark page.** Commit reproducible benchmarks with artifacts:
  latency, cache hit rate, engine success rate and memory footprint.
- **Later: optional Camoufox stealth mode** for teams that need a real browser
  and accept the weight.
- **Later: plugin registry.** A signed index of community engines and scrapers,
  installed with `jiro plugins install`.

## Not planned

- A hosted/managed tier.
- Per-request credits or paid feature gates.
- A proprietary enterprise edition.
- Distributed multi-node mode (SQLite is the supported backend).

## How to support Jiro

- Star the repo: https://github.com/DevAnimecx/jiro
- File issues and PRs.
- Build an engine plugin.
- Sponsor: https://github.com/sponsors/DevAnimecx
