# Jiro 0.5.0 — Self-Hosted Only

**Released: November 30, 2026**

Jiro no longer has a cloud edition. The hosted service, accounts, credits, plan
tiers, license tokens and every code path that existed to support them are gone.
What remains is one MIT-licensed package you run yourself.

## Install

```bash
pip install jirosearch==0.5.0
jiro serve
```

## Highlights

- **One license: MIT.** No tiers, no feature gates, no "contact sales".
- **Engine health you can see.** `/health`, `/health/engines`, `/engines` and
  MCP `list_engines` report per-engine success rates, consecutive failures and
  cooldown. A five-failure breaker demotes an engine instead of removing it.
- **`jiro connect`.** One command configures any of 16 MCP clients, with backup
  and rollback. With no argument it detects every installed client.
- **`POST /context`.** Search, read the top pages and return one cited block
  that fits a token budget. The MCP `get_context` tool exposes the same call.
- **`/search` filters actually work.** Domain, date, category and time-range
  filters are applied, included in the cache key and reported as
  `search_metadata.filtered_out`.

## Breaking

- `jiro auth` and `jiro license` no longer exist.
- `/v1/pro/*` and `/enterprise/*` are not mounted.
- `POST /mcp` remote setup takes `--server URL --api-key KEY`.
- Social and smart responses no longer include `credits_charged`.

The full list is in [CHANGELOG.md](CHANGELOG.md).
