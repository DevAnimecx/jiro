# Jiro Roadmap

Jiro is MIT and self-hosted only. There is no cloud edition, no credit system
and no license server. Every feature listed here ships in the same package that
`pip install jirosearch` gives you.

## Where the project is

| Area | Status |
|------|--------|
| Search | 9 built-in engines, fallback and substitution reporting |
| Social | 12 platforms, normalized output |
| Scraping | HTTP first, structured extraction, caching |
| Agent surface | MCP server, 16 client setup targets, REST API |
| Research | Query graph, evidence packets, durable task runtime |
| Ops | Health, metrics, audit log, compliance controls, per-engine breaker and canary |

## Next

- **v0.5.x — finish line.** Cloud code deleted, licensing and tier gates
  removed, honest docs. Engine reliability ships here: a scheduled canary,
  a breaker that demotes a failing engine instead of failing the request, and
  `/health` reporting per-engine success rates.
- **v0.6 — context endpoint.** Token budgets, freshness windows and
  include/exclude filters in one call, so agents can ask for "the web, shaped".
- **v0.7 — one-command agent connect.** `jiro mcp setup` already detects 16
  clients; the goal is a single command with no JSON editing.
- **Later** — optional Camoufox stealth mode, a public benchmark page with
  committed artifacts, and a plugin registry for engines.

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
