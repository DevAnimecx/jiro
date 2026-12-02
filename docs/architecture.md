# Architecture

One process. One SQLite file. No broker, no cache server, no sidecar.

```text
                    ┌──────────────────────────────────────────┐
  agent / curl ───► │ FastAPI (jiro/server)                    │
                    │  /search /scrape /context /v1/graph/*    │
                    │  /memory /threads /trust /watch /tasks   │
                    │  /mcp (stateless 2026-07-28)             │
                    └───────────────┬──────────────────────────┘
                                    │
        ┌───────────────────────────┼───────────────────────────┐
        ▼                           ▼                           ▼
  ┌───────────┐              ┌─────────────┐            ┌─────────────┐
  │ scraping  │              │ research    │            │ agent       │
  │ 9 engines │              │ graph       │            │ pipeline    │
  │ 12 social │              │ planner     │            │ plan/fetch  │
  │ robots    │              │ evidence    │            │ extract     │
  │ heal      │              │ trust       │            │ cite        │
  └─────┬─────┘              └──────┬──────┘            └──────┬──────┘
        │                           │                          │
        └───────────────────────────┼──────────────────────────┘
                                    ▼
                    ┌──────────────────────────────────────────┐
                    │ SQLite (jiro/db.py, 44 tables)           │
                    │ cache · episodes · facts · snapshots     │
                    │ trust · threads · watches · heal · peers │
                    └──────────────────────────────────────────┘
```

## Module map

| Package | Responsibility | Talks to |
|---------|----------------|----------|
| `jiro/server/` | FastAPI app, routers, middleware, auth dependency | everything |
| `jiro/scraping/` | Engine registry, HTTP/stealth client, parsers, social scrapers, robots, health, canary | network |
| `jiro/search/` | Ranking, expansion, filters, hybrid mode | scraping |
| `jiro/graph/` | Query graph planner, executor, operators, evidence packets | search, scraping |
| `jiro/research/` | Sub-questions, repository, synthesis | graph |
| `jiro/context.py` | Budgeted context assembly | search, scraping |
| `jiro/memory/` | Episodic, semantic, temporal, procedural, trust store | SQLite |
| `jiro/trust/` | Graph, signals, report, overrides | memory |
| `jiro/threads/` | Durable research threads, leases, steering, resume | graph, memory |
| `jiro/watch/` | Rules, checks, diffs, alerts, scheduler | scraping, memory |
| `jiro/heal/` | Detector, repair, validate, patch, fallback | scraping, memory |
| `jiro/query/` | SQL-like parser, planner, executor | search, trust |
| `jiro/agent/` | Recall → discover → plan → search → fetch → extract → synthesise → save | all of the above |
| `jiro/mcp/` | Stateless server, discover, extensions, skills, apps, OAuth | server |
| `jiro/codemode/` | Stub generator, JSON-RPC bridge, sandbox | mcp |
| `jiro/a2a/` | Agent card, peer registry, roles, client, local execution | mcp, memory |
| `jiro/bench/` | 100-query runner and report | HTTP |
| `jiro/runtime/`, `jiro/orchestration/` | Durable tasks, leases, recovery | SQLite |
| `jiro/plugins/`, `jiro/integrations/` | Engine plugins, framework adapters | scraping |

## Request flow: `/search`

1. `server/routers/search.py` validates the request and resolves the orchestrator.
2. `SearchOrchestrator` builds a cache key that includes filters and depth.
3. Cache hit → return immediately with `search_metadata.cached = true`.
4. Miss → order engines by request, config, then health (a tripped breaker moves
   an engine to the back, never out).
5. Each attempt records an outcome in the rolling health window.
6. The first relevant result wins; a substitution is stamped as
   `engine_requested` / `engine_substituted` / `skipped_engines`.
7. Pagination tops up a short page from the same engine.
8. Domain/date/category filters are applied and counted in `filtered_out`.
9. The result is cached and returned.

Nothing in that path touches another process.

## Request flow: `jiro agent`

1. **Recall** - episodic memory for the same question; if the artifact still
   exists on disk, return it (sub-second) unless `--fresh`.
2. **Discover** - one search, read the titles, name real entities.
3. **Plan** - parse `For each: a, b, c` into columns.
4. **Search** - one query per entity, fanned out with a semaphore.
5. **Fetch** - read the top pages; fall back to the snippet when a page fails.
6. **Extract** - deterministic sentence selection per attribute and source.
7. **Validate** - group agreeing values, apply trust, flag disagreements.
8. **Synthesise** - extractive answer, or a model-written one if a key/Ollama is
   configured. A model cell without a real source id is dropped.
9. **Save** - `jiro_research/<slug>.md` + `.json`.
10. **Remember** - one episode plus one semantic fact per filled cell.
11. **Trust** - posteriors move only when two independent domains agree.

The model never supplies a URL. Every citation is a page the run fetched or read
as a snippet.

## Storage

`db.path` is the only durable store. Tables are additive across migrations; a
startup sweep requeues unfinished threads and expired leases.

| Area | Tables (examples) |
|------|-------------------|
| Cache | `cache_entries` |
| Keys / auth | `api_keys`, `oauth_clients`, `oauth_tokens` |
| Memory | `memory_episodes`, `memory_facts`, `memory_url_snapshots`, `memory_engine_stats`, `memory_domain_trust` |
| Trust | `trust_edges`, `trust_overrides` |
| Threads | `research_threads`, `research_thread_nodes`, `research_thread_steering` |
| Watches | `watch_rules`, `watch_checks`, `watch_events` |
| Heal | `heal_schemas`, `heal_patches`, `heal_samples` |
| Tasks | `tasks`, `task_leases` |
| A2A | `a2a_peers`, `a2a_tasks` |
| Audit | `audit_log` (hash-chained) |

WAL mode is enabled. The database is not safe on a network filesystem; keep it
on local disk. One writer process is the supported shape, which is why the Helm
chart runs one replica.

## Design constraints

These are deliberate, and tests enforce several of them:

1. **No cloud.** No Firebase, Stripe, Supabase, billing or hosted tier. A test
   fails if those imports return.
2. **SQLite only.** No Redis, no Postgres, no external queue. Removed code
   paths are deleted, not flagged off.
3. **BYOK or local models.** No hardcoded keys. Every LLM feature has a
   deterministic offline path.
4. **No silent fallback.** Engine substitution, truncation, skipped sources and
   unresolved claims are reported in the response.
5. **Citations are fetched pages.** A model cannot invent a source id.
6. **The image stays small.** Alpine, non-root, no browser by default, gated
   under 500 MB in CI.
7. **Stateless MCP.** No handshake, no session id; every request is complete.

## Where to read next

- [API reference](api.md) - routes and payloads
- [Setup](setup.md) - config, auth, Docker, Helm
- [MCP](mcp.md) - protocol, extensions, skills, apps
- [Agent](agent.md) - the research pipeline
- [Memory](memory.md) - what is stored and how to delete it
- [Performance](performance.md) - budgets and the container
