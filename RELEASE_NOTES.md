# Jiro 0.6.3 — Receipts

**Released: December 19, 2026 · Self-hosted only · MIT · Free**

0.6.3 makes answers checkable and brings your own files into the same search.
Every verified answer is an evidence packet with claim-level receipts: exact
quote spans, source URLs, fetch times, snapshot SHA-256 hashes, and honest
refusals when the evidence is missing. Private collections, an offline
Workbench, a hash-chained provenance ledger and audit packs ship in the same
single-process SQLite install.

```bash
pip install --upgrade jirosearch==0.6.3
jiro up
```

## Highlights

- **Verified answers with receipts** — `jiro ask "..." --verified`,
  `POST /ask`, MCP `ask`. Claims are `verified`, `partial` or `unsupported`;
  conflicting sources are flagged; unsupported answers become a stored
  `insufficient_evidence` refusal instead of a guess.
- **Verify anything** — `jiro verify "claim" --scope web`,
  `jiro verify --packet <id>`, `jiro verify --pack audit.zip`; `POST /verify`.
- **Private Collections** — register folders, ingest files, URLs or text, and
  search locally with SQLite FTS5/BM25. Every hit is labeled `private`.
- **Workbench** — `jiro up` serves `/workbench`: Ask with receipt cards, Search,
  Collections, Provenance/Audit and Engine Health. Self-contained, same-origin
  CSP, no CDN or Node build.
- **Provenance ledger & audit packs** — append-only hash-chained SQLite ledger
  with update/delete triggers; `jiro audit export` (`jsonl`, `a12`),
  `jiro audit pack`, `jiro audit verify`.
- **Easier distribution** — `jiro connect --profile minimal` limits MCP clients
  to `search`, `get_context`, `scrape`, `ask`, `verify`, `collections`;
  `jiro migrate cse` checks a codebase for Google Custom Search Engine usage and
  translates CSE query parameters.

## Try it

```bash
jiro up                                                      # Workbench
jiro ask "When was Python first released?" --verified        # receipts
jiro verify "Python was created by Guido van Rossum." --scope web
jiro collections create "Notes"
jiro collections ingest col_... root://notes/launch.md
jiro audit pack --out audit.zip && jiro audit verify audit.zip
jiro migrate cse --path . --params "q=ai+act&cx=abc&num=5&start=1"
```

## Upgrade

```bash
pip install --upgrade jirosearch==0.6.3
jiro --version   # jiro v0.6.3
```

Additive schema and configuration (`collections`, `receipts`); existing 0.6.x
databases open in place. See [docs/receipts.md](docs/receipts.md) and
[CHANGELOG.md](CHANGELOG.md) for the full list.

---

# Jiro 0.6.1 — The CLI, rebuilt

**Released: December 2, 2026 · Self-hosted only · MIT · Free**

0.6.1 is a focused UX release. The command line now feels like a product, not a
flag list: a home screen, a default search command, an interactive prompt with
history and completion, result cards you can scan, and clipboard/browser
handoffs. The API, database and MCP surfaces are unchanged.

```bash
pip install --upgrade jirosearch==0.6.1
jiro
```

## What changed

- **`jiro`** — home screen with server status, four next steps and a grouped
  command palette.
- **`jiro search "..."`** — no `web` subcommand needed; flags work before or
  after the query.
- **`jiro search`** — interactive prompt with history, completion and a live
  toolbar (`/engine`, `/num`, `/json`, `/open`, `/copy`).
- **Result cards** — engine, cache, latency, clickable titles, domains,
  snippets and the top URL.
- **`--copy` / `--open`** — send the top result to the clipboard or a browser.
- **`jiro engines`** — every engine, its result types and notes (`--json` too).
- **`jiro scrape`** — the same cards, spinners and error panels, plus
  `--copy`/`--open`.
- **`jiro serve --open`** — a serving panel with API, docs, MCP and health URLs.
- **Clean installs** — `prompt-toolkit` is declared, so the full prompt works
  after `pip install`.

## Upgrade

```bash
pip install --upgrade jirosearch==0.6.1
jiro --version   # jiro v0.6.1
```

No API, schema or config changes. 0.6.0 databases open as-is.

---

# Jiro 0.6.0 — The Agentic Era

**Released: December 2, 2026 · Self-hosted only · MIT · Free**

0.6 turns a search API into an agent surface. One command answers a question
with a cited table. Answers are remembered. Sources are watched. Scrapers repair
themselves. The MCP server has no session, teaches the client how to use it, and
can render a panel. Two Jiro instances can delegate to each other. And the whole
thing still runs from one SQLite file in one sub-500 MB Alpine image.

```bash
pip install jirosearch==0.6.0
jiro agent "compare the top 3 vector databases: license, language, GitHub stars"
```

## The 15 changes

| # | Change | Try it |
|---|--------|--------|
| T1 | Cloud, billing and tiers removed for good | `grep -r "stripe\|firebase\|supabase" jiro/` returns nothing |
| T2 | MCP `2026-07-28`: stateless, no handshake, no `Mcp-Session-Id` | `POST /mcp` with `MCP-Protocol-Version` |
| T3 | Six MCP skills the server serves to the agent | `GET /mcp/skills` |
| T4 | Memory: episodic, semantic, temporal, procedural, trust | `jiro memory search "vector db"` |
| T5 | Durable research threads with steering and resume | `jiro thread "How do vector DBs compare?"` |
| T6 | Watches with diffs and MCP events | `jiro watch add https://example.com --every 1h` |
| T7 | Self-healing scrapers with validation and rollback | `jiro heal --all` |
| T8 | Web-as-database: SQL-like queries over the web | `jiro query run "SELECT title, url FROM web WHERE q='...'"` |
| T9 | Trust graph with confidence intervals and overrides | `jiro trust --report` |
| T10 | Code Mode: Python/JS stubs plus a language-level sandbox | `python -c "from jiro.codemode import build_manifest; print(build_manifest().prompt())"` |
| T11 | Agent-to-agent delegation with role allowlists | `jiro network delegate --role researcher` |
| T12 | MCP Apps dashboard, rendered inside the host | call the `dashboard` tool |
| T13 | `jiro agent`: one command, cited research, saved report | `jiro agent "..."` |
| T14 | Performance budgets and a smaller container | `pytest tests/test_performance.py` |
| T15 | `jiro bench`, CI image gate, published benchmark data | `jiro bench` |

## Highlights

- **One command research.** `jiro agent` discovers entities, plans columns from
  `For each: ...`, searches and reads sources in parallel, quotes a value per
  cell, flags disagreements instead of averaging them, writes
  `jiro_research/<slug>.md` and `.json`, and stores an episode. Re-running the
  question returns the saved report in under a second. No model required; BYOK
  or local Ollama only improves entity choice and prose.
- **Memory that is a file.** Episodes, facts, URL snapshots, engine statistics
  and trust posteriors live in the same SQLite database. `sqlite-vec` is used
  when present, with a pure-Python cosine fallback. `POST /memory/forget` hard
  deletes and verifies.
- **A stateless MCP server.** `server/discover`, per-request `_meta`, routable
  `Mcp-Method`/`Mcp-Name` headers, cacheable list results, tasks/events/skills/
  apps extensions, OAuth 2.1 with CIMD and an EMA/ID-JAG path. Legacy sessions
  still work for older clients.
- **A UI, not a wall of text.** The `dashboard` tool renders engine health, the
  last three threads, cache hits and the top trust scores inside any MCP Apps
  host. Buttons are `tools/call`; every mutation hits the audit chain.
- **Agents delegate to agents.** A peer registry in SQLite, optional mDNS, four
  hard role allowlists, and provenance on every result. A client rejects a
  result whose provenance does not match the peer it called.
- **The deployment is one process.** No Redis, no Postgres, no sidecar. Alpine,
  non-root, no browser in the default image, gated under 500 MB in CI.
- **The benchmark ships with it.** 100 published queries, two passes, p50/p95/
  p99, cache-hit rate, average citations, and a domain-match accuracy signal.
  `--offline` is labelled synthetic so it cannot be passed off as web latency.

## Breaking changes

- **MCP default is `2026-07-28`.** Clients that only speak `initialize` still
  negotiate a legacy session, but a client that sends no `MCP-Protocol-Version`
  and no `_meta` is rejected rather than guessed at.
- **Redis and Postgres paths are gone.** `cache.type` is `sqlite` or `memory`.
  `jiro/redis_cache.py` and `jiro/cache_advanced.py` no longer exist.
- **`jiro_premium` is gone.** No feature is license-gated.
- **Python 3.11+.** 3.10 is no longer tested.

## Upgrade from 0.5.x

```bash
pip install --upgrade jirosearch
jiro serve            # additive migrations run on startup
```

Back up `~/.jiro/jiro.db` first if you care about memory, trust and threads.
Nothing is dropped; the new tables are additive. If you set `cache.type: redis`,
switch to `sqlite` (the default) before starting.

## Numbers

| Gate | Budget | Where |
|------|--------|-------|
| Cache hit, direct and through the orchestrator | p95 < 50 ms | `tests/test_performance.py` |
| 100 concurrent searches | p99 < 10 s, zero errors | `tests/test_performance.py` |
| Fetched-page overhead | p95 < 2 s | `tests/test_performance.py` |
| Runtime image | < 500 MB | `scripts/check_image_size.py` in CI |

Real-engine latency is whatever your network and engines do that day; run
`jiro bench` and keep the JSON. The protocol and its limits are in
`benchmarks/standard/README.md`, and `comparison.md` explains why there is no
invented Crawl4AI/Firecrawl row.

## Thanks

MIT, no account, no quota from us. If Jiro saves you a vendor bill, star the
repo or sponsor the work: https://github.com/sponsors/DevAnimecx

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
