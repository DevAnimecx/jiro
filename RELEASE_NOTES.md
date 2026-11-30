# Jiro 0.6.0 — Nexus

**Self-hosted only. MIT. Free.**

The 0.6 line finishes the cloud removal and moves the agent surface to the
stateless MCP 2026-07-28 protocol.

## Install

```bash
pip install jirosearch==0.6.0
jiro serve
```

## Highlights

- **One package, no tiers.** `jiro_premium/`, the legacy cloud credential
  migration and the last "Pro subscription" copy are gone.
- **No cloud dependency gate.** A test fails if `firebase_admin`, `stripe`,
  `supabase`, `jiro.cloud` or `jiro_cloud` reappears in the package.
- **SDK versions aligned.** Python, JavaScript and Go SDKs plus the npm CLI
  wrapper report 0.6.0.

---

# Jiro 0.5.1 — Self-Hosted Only

**Released: November 30, 2026**

Jiro no longer has a cloud edition. The hosted service, accounts, credits, plan
tiers, license tokens and every code path that existed to support them are gone.
What remains is one MIT-licensed package you run yourself.

## Install

```bash
pip install jirosearch==0.5.1
jiro serve
```

## Highlights

- **Fresh installs start.** Auth is off by default on loopback, so `jiro serve`
  works with no config. Enable auth and set a >=32-byte secret before exposing
  the API.
- **Auth has a first key.** Set `JIRO_ADMIN_KEY` and the server seeds an admin
  key whenever none exists, so turning auth on no longer locks you out of
  `/api-keys`.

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
