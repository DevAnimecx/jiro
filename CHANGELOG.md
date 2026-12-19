# Changelog

All notable changes to Jiro will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.6.3] - 2026-12-19

**"Receipts."** Search the web and your own files; every answer carries
receipts. Verified answers with claim-level quotes, private local collections,
an offline Workbench, a hash-chained provenance ledger with audit packs, and an
easier way to connect agents. Additive schema; existing databases open in place.

### Added
- **Receipts Engine (`jiro.receipts/v1`).** `POST /ask`, `jiro ask --verified`,
  and the MCP `ask` tool return evidence packets where each claim carries an
  exact quote span, source URL, fetch time, snapshot SHA-256, engine requested vs
  served, and disagreement flags. Claim statuses are `verified`, `partial` and
  `unsupported`. Numeric and negation conflicts across related sources are
  flagged (`conflict:numeric`, `conflict:negation`) and downgrade the packet.
- **Refusals.** When no source supports an answer, Jiro returns a stored,
  hash-sealed packet with `status: "insufficient_evidence"` and a first-class
  `refusal {type, reason, message}`. Reasons include `no_sources`,
  `no_collection_sources`, `web_retrieval_failed`, `no_claims`,
  `no_supported_claims`, and `no_supporting_quote`.
- **Verification.** `POST /verify`, `jiro verify <claim>`, `jiro verify --packet`,
  `--claim-id`, and `--pack` re-check stored packets, individual claims, free
  claims, and audit packs against stored snapshots without network access.
- **Private Collections.** SQLite FTS5/BM25 search over text-like files
  (`.txt`, `.md`, `.html`, `.json`, `.jsonl`, `.csv`, `.log`), inline text and
  URLs ingested through the shared scraper. Operator-registered roots
  (`collections.roots` / `JIRO_COLLECTION_ROOTS`) with `root://alias/rel`
  support; anything outside a root is refused. Re-ingest skips identical content
  (`unchanged`), changed content updates in place; hits are labeled `private`.
  REST `/collections/*` and CLI `jiro collections list|create|ingest|search|docs|doc|remove-doc|delete|roots`.
- **Offline Workbench.** `jiro up` serves `/workbench` from the same Python
  process: Ask with receipt cards, Search, Collections, Provenance/Audit, and
  Engine Health. Self-contained HTML/CSS/JS with strict
  `Content-Security-Policy: default-src 'self'`; no CDN, no Node build, no
  inline scripts or styles.
- **Provenance ledger.** Append-only, hash-chained `retrieval_ledger` SQLite
  table with triggers refusing `UPDATE`/`DELETE`. `GET /provenance/summary`,
  `/ledger`, `/verify`, `/export?format=jsonl|a12`, `/audit-pack`;
  `jiro audit verify|export|pack`.
- **Audit packs.** Zip with `manifest.json` (per-file SHA-256),
  `ledger.jsonl`, `ledger_a12.json`, `verification_report.json`,
  `methodology.md`, `version.json`, `config.redacted.json`, `packets/*.json` and
  referenced `snapshots/*.json`. `jiro audit verify pack.zip` checks the
  manifest, rejects unlisted files, verifies the ledger chain/head and packet
  hashes. Per-packet bundles via `GET /receipts/{id}/bundle` and
  `jiro audit pack --packet <id>`.
- **MCP tools and profiles.** New MCP tools `ask`, `verify`, and `collections`
  (list/create/ingest/search/documents/delete). `--profile minimal` (or
  `JIRO_MCP_PROFILE=minimal`) exposes only `search`, `get_context`, `scrape`,
  `ask`, `verify`, `collections`; other tools return `INVALID_PARAMS` with the
  available set. `jiro connect --profile minimal` writes the flag into client
  configs.
- **Google CSE migration.** `jiro migrate mapping` and `jiro migrate cse` scan a
  project for Custom Search Engine usage and translate CSE query parameters
  (`q`, `num`, `start`, `safe`, `hl`, `gl`, `lr`, `siteSearch`, `searchType`,
  `dateRestrict`) into a `/search.json` request with explicit deviations for
  non-portable parameters.

### Changed
- MCP tool count is now 29. The `dashboard` MCP App surfaces receipts and
  provenance.
- HTTP API grows from 115 to 132 paths; `openapi-3.1.json` regenerated.
- `jiro mcp` and `jiro connect` accept `--profile full|minimal`.
- `jiro serve` and `jiro up` share one launcher; `jiro up --open` opens the
  Workbench.

### Upgrade
```bash
pip install --upgrade jirosearch==0.6.3
jiro --version   # jiro v0.6.3
jiro up          # http://127.0.0.1:8000/workbench
```

Note: verification is deterministic and offline (exact quotes, hashes, simple
numeric/negation conflicts) and audit packs support record-keeping and review,
not legal certification. PDF ingestion, embeddings and vector search are not
part of 0.6.3.

## [0.6.1] - 2026-12-02

**The CLI, rebuilt.** A focused UX release: the command line now has a home
screen, a default search command, a real interactive prompt, clipboard and
browser handoffs, and one visual language for every result. No API, database or
config changes; drop-in upgrade from 0.6.0.

### Added
- **A home screen, not a help dump.** `jiro` with no arguments shows the brand,
  server status, four next steps and a grouped command palette.
- **`jiro search "..."` works without `web`.** A bare query routes to search;
  flags can come before or after the query. `jiro search` alone opens the
  interactive prompt.
- **Interactive search with prompt_toolkit.** Persistent history in
  `~/.jiro/search_history`, word completion for commands and engines, a live
  toolbar for engine/num/json/open/copy, and `/engine`, `/num`, `/json`,
  `/open`, `/copy`, `/clear`, `/help`, `/quit`.
- **Results built for scanning.** Engine badge, cached badge, latency,
  clickable titles, domains, snippets and the top URL. `--copy` and `--open`
  hand the top result to the clipboard or browser; the next `jiro scrape`
  command is printed for you.
- **`jiro engines`.** Lists every registered engine, the result types it
  supports and notes; `--json` for scripts.
- **`jiro scrape --copy/--open` and spinners.** Search-then-read and direct
  reads share the same progress and error panels.
- **`jiro serve --open`.** Prints a serving panel with API, docs, MCP and health
  URLs, then opens `/docs` when asked.
- **Narrow-terminal home screen.** Falls back to the compact mark under 80
  columns.
- **`prompt-toolkit` is now a declared dependency**, so a clean install gets the
  full interactive prompt instead of the plain-input fallback.

### Changed
- **One design system.** `jiro/cli_ui.py` now owns the palette, wordmark, status
  lines, panels, result cards, progress, clipboard, browser and home screen.
- **Errors are panels with a next step.** Unknown engines, failed searches,
  empty scrapes and unreadable pages explain the fix instead of printing a raw
  exception.
- **README and docs are CLI-first.** `pip install jirosearch` is followed by
  `jiro`, `jiro search` and `jiro agent`; the HTTP API is still one command away.

### Fixed
- `jiro search` no longer falls through to an empty result set on an unknown
  engine; it exits 2 with the available list.
- Piped input no longer crashes the interactive prompt on Windows when
  prompt_toolkit cannot find a console screen buffer.

### Upgrade
```bash
pip install --upgrade jirosearch==0.6.1
jiro --version   # jiro v0.6.1
```

## [0.6.0] - 2026-12-02

**"The Agentic Era."** Fifteen changes that turn a search API into an agent
surface: one command research, durable memory, threads, watches, self-healing
scrapers, a trust graph, a stateless MCP server with skills and apps, agent
delegation, and a smaller container to run it all in.

| # | Change | Where |
|---|--------|-------|
| T1 | Cloud removed, version bumped, repo cleaned | `jiro/`, `pyproject.toml` |
| T2 | MCP 2026-07-28: stateless, no handshake, no session id | `jiro/mcp/` |
| T3 | MCP skills: the server teaches the agent | `jiro/mcp/skills/` |
| T4 | Memory layer: episodic, semantic, temporal, procedural, trust | `jiro/memory/` |
| T5 | Persistent research threads with steering and resume | `jiro/threads/` |
| T6 | Live watches with diffs and MCP events | `jiro/watch/` |
| T7 | Self-healing scrapers with validation and rollback | `jiro/heal/` |
| T8 | Web-as-database SQL-like queries | `jiro/query/` |
| T9 | Trust graph and source reputation | `jiro/trust/` |
| T10 | Code Mode: Python/JS stubs and a language-level sandbox | `jiro/codemode/` |
| T11 | Agent-to-agent delegation with role allowlists | `jiro/a2a/` |
| T12 | MCP Apps dashboard | `jiro/dashboard.py`, `jiro/mcp/apps/` |
| T13 | `jiro agent`: one-command cited research | `jiro/agent/` |
| T14 | Performance budgets and a sub-500 MB Alpine image | `Dockerfile`, `tests/test_performance.py` |
| T15 | `jiro bench`, CI image gate, public benchmark data | `jiro/bench/`, `.github/workflows/ci.yml` |

### Added
- **`jiro bench` - the benchmark ships with the product.** 100 published
  queries, two passes, honest percentiles.
  - `jiro/bench/queries.py`: the standard 100-query set, also published as
    `benchmarks/standard/queries.json`.
  - `jiro/bench/runner.py`: pass 1 forces `fresh=true`, pass 2 measures the
    cache; nearest-rank p50/p95/p99, cache-hit rate, average citations and a
    domain-match accuracy signal.
  - `jiro bench` CLI: `--base-url`, `--limit`, `--concurrency`, `--passes`,
    `--json`, `--out`, `--allow-errors`, and `--offline` for a harness-only run
    that is labelled `synthetic` in every report.
  - `benchmarks/standard/README.md`: the protocol and its limits;
    `benchmarks/standard/comparison.md`: how to run Crawl4AI and Firecrawl on
    the same set, and why this repository publishes no fabricated row for them.
  - `docs/benchmarks.md`, `tests/test_bench.py` (19 tests).
- **CI now builds and gates the image.** `.github/workflows/ci.yml` adds a
  Docker job that builds the Alpine image, runs
  `scripts/check_image_size.py --limit-mb 500`, boots the container and waits
  for `/health`. Live engine tests (Google, DuckDuckGo, Brave) run on `main` and
  on demand. `release.yml` installs the built wheel in a clean venv on Linux,
  macOS and Windows, then runs `--version` and `jiro bench --offline`.
- **Bing parser recovers a missing link.** Bing sometimes serves the title
  anchor without an `href` and puts the destination in the visible `<cite>`.
  Those results used to have an empty `link`, which made every downstream
  citation useless; the parser now reconstructs the URL from the cite label.
- **Clean installs survive selectolax 1.x.** `jiro/heal/extract.py` now imports
  the lexbor backend, so a wheel installed with the latest selectolax starts
  instead of raising `ImportError: Modest backend is deprecated`.
- **OAuth form posts declare their parser.** `python-multipart` is now a
  runtime dependency, so the OAuth endpoints parse form bodies instead of
  returning 500 in a clean install.
- **Performance budgets and a smaller container.** The default deployment is
  one process, one SQLite file and one Alpine image.
  - `tests/test_performance.py`: cache hits p95 < 50 ms, 100 concurrent searches
    p99 < 10 s, fetched-page overhead p95 < 2 s, all offline against a real
    SQLite database.
  - `scripts/check_image_size.py` fails CI when the built image exceeds 500 MB.
  - `Dockerfile`: Alpine, multi-stage wheel build, non-root `jiro` user, no
    compiler in the runtime layer, no Chromium/Playwright/Camoufox.
  - Proxy rotation gained `list_file`, configurable failure threshold/cooldown
    and an opt-in `check_health()` probe on top of the existing circuit breaker.
  - Removed the remaining Redis/Postgres code paths (`redis_cache.py`,
    `cache_advanced.py`, Redis session/rate-limit branches) so "SQLite only" is
    true in code, not just in the docs. `docs/performance.md` records the
    budgets and the honest limits.
- **`jiro agent` - one-command autonomous research.** One question produces a
  cited comparison table, a prose answer, a saved report and durable memory.
  - `jiro/agent/`: recall, discovery, planning, parallel search, page reading,
    deterministic extraction, cross-source validation, synthesis, storage.
  - `jiro agent "..."` parses `For each: pricing, features, ...` into columns and
    names from the discovery results into rows.
  - Values are quoted from the source, with a confidence derived from independent
    domain agreement and trust. Disagreeing sources are flagged, never averaged.
  - Output: `jiro_research/<slug>.md` and `.json` (schema version 1, cells with
    source ids, trust, contradictions and stage timings).
  - Re-running the same question reads the saved artifact from episodic memory
    and returns in under a second; `--fresh` forces a new run.
  - Filled cells become semantic facts; corroborated cells move trust posteriors.
  - Works with no model (extractive) and BYOK or local Ollama for entity choice
    and prose; a model-proposed cell without a real source id is dropped.
  - `tests/test_agent.py`: 27 tests, including end-to-end runs against fake
    search, fetch, memory and trust, plus the cache-hit and cache-miss paths.
- **MCP Apps dashboard ("the agent gets a UI, not a wall of text").** Calling
  the new `dashboard` tool renders an interactive panel inside MCP Apps hosts.
  - Engine health (9 indicators), the last three research threads, cache hits
    and the top five trust scores with 95% intervals.
  - Buttons are tool calls: `kill_thread` cancels a research thread, `add_watch`
    registers a URL or topic, `run_benchmark` times engine instantiation.
  - `jiro/mcp/apps/template.json` declares no network, no storage, no
    navigation; `dashboard.html` is self-contained.
  - Every mutation is appended to the audit chain as an `mcp_app` event.
  - `tests/test_mcp_apps.py`: 24 tests covering the template, the panel, the
    snapshot, each action and the served resource.
- **Agent-to-agent delegation ("one Jiro asks another").** Instances register
  each other locally, delegate a task in a named role, and get the answer back
  with provenance.
  - `jiro/a2a/`: agent card, role -> tool allowlists, SQLite peer registry,
    optional mDNS discovery, outbound client and local execution.
  - Roles are a security boundary: `researcher`, `social`, `compliance` and
    `monitoring` each expose a fixed subset of the 26 MCP tools, enforced by the
    receiving instance.
  - Every result carries the instance, role, tools, engines, sources, trust
    scores and latency. A client rejects a result whose provenance does not
    match the peer it called.
  - REST: `/.well-known/agent-card.json`, `/v1/a2a/card`,
    `POST /v1/a2a/tasks`, `GET /v1/a2a/tasks`.
  - CLI: `jiro network add|list|remove|discover|card|delegate`.
  - `tests/test_a2a.py`: 42 tests, including two ASGI instances discovering and
    delegating to each other.
- **Code Mode compatibility ("write code, not tool calls").** Jiro's 26 MCP
  tools become Python and JavaScript function stubs, so a Code Mode client loads
  them on demand instead of carrying 26 schemas in the prompt.
  - `jiro/codemode/manifest.py`: generates stubs, input schemas and output types
    from the published MCP schemas, so signatures cannot drift from the tools.
  - `jiro/codemode/bridge.py`: a narrow JSON-RPC bridge to `/mcp` with a tool
    allowlist, call budget, byte caps, a timeout, loopback-only URLs and no
    redirects. It speaks the stateless MCP 2026-07-28 envelope.
  - `jiro/codemode/sandbox.py`: runs agent code with no imports, no filesystem
    builtins, no dunder access and no direct network; exposes only the `jiro`
    facade, with step, time, output and value budgets.
  - `docs/codemode.md`: 3-step setup for Claude Code, OpenCode and Codex, plus
    the sandbox limits and troubleshooting.
  - `tests/test_codemode.py`: 52 tests covering stub/schema parity, the
    stateless envelope (including the server's own validator), allowlists and
    budgets, capability refusals, and end-to-end `run_code` calls.
- **Trust graph + source reputation ("Jiro knows who to trust").** The Beta
  posterior from v0.5 becomes a graph: domain nodes, corroboration and
  contradiction edges, four visible signals, a ranked report with confidence
  intervals, and manual overrides that `web_query` honours.
  - `jiro/trust/signal.py`: lexical cross-source comparison derives `accuracy`,
    `freshness` (30-day half-life), `consistency` and `corroboration`. Similar
    text with conflicting numbers is a contradiction; a domain never
    corroborates itself.
  - `jiro/trust/graph.py`: `TrustGraph` stores canonical, owner-scoped edges in
    the new `trust_edges` table; `TrustEngine` combines the graph with the T4
    `TrustStore` and feeds completed `web_query` results back as bounded
    evidence.
  - `jiro/trust/report.py`: ranked report with 95% Beta intervals, a 30-day
    default window, and zero-width intervals for overrides.
  - `jiro/trust/api.py`: `GET /trust?domain=`, `GET /trust/report`,
    `GET /trust/graph`, `POST /trust/override`, `DELETE /trust/override`.
  - `jiro trust` CLI: `--report`, `--days`, `--set DOMAIN --score`,
    `--clear`, `--json`, plus a single-domain view with signals and edges.
  - `memory_domain_trust` gains override awareness; `trust_overrides` stores
    score, reason and timestamps, and observations keep accumulating underneath
    so clearing an override reveals the current posterior.
  - `web_query` records trust evidence after each query by default; a failed
    trust write is logged and never fails the query. Disable with
    `web_query.record_trust: false`.
  - `docs/trust.md`: signals, calibration, CLI, REST and limitations.
  - `tests/test_trust.py`: 50 tests covering signals, edge accumulation,
    divergence after contradictions, the 20-query calibration range, overrides,
    `web_query` filtering, lone sources not being rewarded, report windows, CLI
    and REST owner scoping.
- **Web-as-database ("Query the web like SQL").** `web_query` runs a restricted
  SQL-like query, filters by domain, freshness and the T4 trust graph, and
  returns sentence-level facts where every fact keeps the URL that supports it.
  - `jiro/query/parser.py`: tokenizer and parser for
    `SELECT ... FROM web WHERE ... ORDER BY ... LIMIT ...`. Unknown fields,
    unsupported `OR`, bad durations and unterminated strings raise a
    `WebQueryParseError` with a character position and a hint.
  - `jiro/query/planner.py`: maps `freshness` to the engine `time_range`,
    pushes domains down as include/exclude filters, and sizes the fetch budget.
  - `jiro/query/executor.py`: parallel engine searches, URL merge, date/domain/
    trust filters, optional page fetches, and claim extraction through the
    existing packet builder.
  - `jiro/query/schema.py`: typed result models — `facts`, `sources`,
    `confidence`, `freshness` and `trust`.
  - `jiro query` CLI: `run`, `parse` (offline validation) and `example`.
  - `web_query` MCP tool: `web_query(sql) -> {facts, sources, confidence}`.
  - Packaged confidence combines claim strength, rank, trust, freshness and
    independent-source support; blocked/undated results are counted in
    `diagnostics.excluded`.
  - `tests/test_web_query.py`: 52 tests covering the example query, ten
    grammar variants, parse-error hints, plan mapping, freshness/trust/domain
    filtering, ordering, limits, fetch failure fallback, the real trust store
    and the MCP tool contract.
- **Self-healing scrapers ("Jiro fixes itself").** A selector that stops
  matching is detected on the next scrape cycle, repaired from the page, tested
  against sample pages, and hot-patched — or rejected with the previous schema
  kept and the attempt flagged for review.
  - `jiro/heal/detector.py`: selector missing, layout shift, schema mismatch,
    blocked and upstream-error classification. Blocked pages are reported but
    never "repaired".
  - `jiro/heal/repair.py`: BYOK/Ollama JSON proposal first, deterministic
    class/id/tag heuristic as the always-available fallback.
  - `jiro/heal/validate.py`: a candidate passes only when at least
    `min_pass_rate` (default 80%) of the sample pages yield records with every
    required field.
  - `jiro/heal/patch.py`: three additive tables — `heal_schemas`,
    `heal_patches`, `heal_samples` — with an append-only before/after diff for
    every attempt.
  - `jiro/heal/fallback.py`: a failed or untrusted repair keeps the previous
    version and sets `review_required`.
  - `jiro heal` CLI: `--all`, `--scraper NAME`, `--dry-run`, `--history`;
    `jiro logs --heal` prints the patches with their diffs.
  - `tests/test_heal.py`: 42 tests covering detection, extraction, heuristic
    and LLM repair, validation thresholds, fallback, storage, the end-to-end
    rename-and-heal path, the extractor adapter and the CLI.
- **Live web monitoring ("Jiro watches the web").** Durable URL, topic and
  social watches, checked by an in-process scheduler, with text diffs and
  proactive MCP events.
  - `jiro/watch/manager.py`: create, claim, check, diff, alert and prune. An
    atomic `next_check_at` claim means two processes sharing one SQLite file
    never check the same rule twice.
  - `jiro/watch/diff.py`: deterministic offline text diff (a one-word change is
    counted) with an optional ONNX similarity score and a Jaccard fallback.
  - `jiro/watch/rules.py`: three additive tables — `watch_rules`,
    `watch_checks`, `watch_events`.
  - `jiro/watch/alerts.py`: `mcp` (default), `log`, `none` and
    `webhook:https://...` delivery. A failed webhook never fails the check.
  - `jiro watch` CLI: `add`, `list`, `remove`, `pause`, `resume`, `check`,
    `history`, `run`.
  - `events/list`, `events/poll`, `events/stream` and `events/subscribe` now
    merge owner-scoped `watch.changed` and `watch.error` events into the
    existing stateless event stream.
  - `tests/test_watch.py`: 57 tests covering durations, config clamping,
    diffs, conditions, alerts, baseline → unchanged → changed, error recovery,
    owner scoping, atomic claims, pruning, removal and MCP event merging.
- **Persistent research threads ("Agent Manager").** A thread is a durable,
  steerable, resumable research question — no Celery, no Redis, no external
  queue.
  - `jiro/threads/manager.py`: plan → execute (parallel sub-queries) →
    validate → synthesize → complete, with a lease so two processes cannot
    drive one thread.
  - `jiro/threads/state.py`: three additive tables —
    `research_threads`, `research_thread_nodes`, `research_thread_steering`.
  - `jiro/threads/resume.py`: startup sweep that requeues unfinished threads
    and continues from the last completed node.
  - `jiro/threads/steer.py`: deterministic mid-flight grammar for
    `add source`, `add query`, `narrow`, `stop`, `pause` and `cancel`.
  - `jiro thread` CLI: `spawn`, `status`, `steer`, `kill` (pause by default,
    `--hard` to cancel), `resume`, `result`, `list`.
  - `research_thread` MCP tool, plus thread-aware `tasks/get`,
    `tasks/update` (steering) and `tasks/cancel`.
  - `/threads` REST router: create, list, status, result, steer, pause,
    resume, cancel.
  - `tests/test_threads.py`: 31 tests covering spawn → poll → steer → complete,
    pause → restart → resume without re-running searches, five concurrent
    isolated threads, lease contention, ownership, the parser and the MCP
    Tasks extension.
- **Agent memory layer ("Jiro Remembers").** Built-in, local, single-file
  memory — no Mem0, Zep, Letta, Postgres or Redis.
  - `jiro/memory/trust.py`: rolling per-domain trust with a Beta posterior and
    four EWMA evidence components (accuracy, freshness, consistency,
    corroboration). No hand-set tiers.
  - `jiro/memory/temporal.py`: content-hashed URL snapshots with timeline,
    diff, staleness and retention. Re-scraping an unchanged page adds no row.
  - `jiro/memory/procedural.py`: engine outcome statistics per deterministic
    query pattern, Laplace-smoothed, with an evidence-gated recommendation.
  - `jiro/memory/dream.py`: scheduled or on-demand consolidation that expires
    working memory, applies retention, and supersedes near-duplicate episodes
    while keeping an auditable `superseded_by_id` link.
  - `jiro/memory/semantic.py`: deterministic offline fact extraction plus an
    optional LLM extractor (BYOK or local Ollama) that falls back offline.
  - `jiro/memory/episodic.py`: every search, scrape and agent run becomes an
    episode; writes are best-effort and never fail the request.
  - `jiro/memory/store.py`: `sqlite-vec` nearest-neighbour search when the
    extension is present, with a pure-Python cosine fallback.
  - `jiro/memory/embeddings.py`: local ONNX MiniLM and deterministic hash
    backends. No embedding backend calls an API.
  - `jiro/memory/api.py`: `/memory/search`, `/trust`, `/timeline`, `/diff`,
    `/stats`, `/engines`, `/facts`, `/extract`, `/snapshots`, `/dream`,
    `/forget`. Identity comes from the authenticated key, never a parameter.
  - `jiro memory` CLI: `search`, `stats`, `trust`, `timeline`, `diff`,
    `engines`, `dream`, `forget`.
  - `POST /memory/forget` hard-deletes memories, trust rows, snapshots, engine
    statistics and indexed vectors, and returns a verification block.
- Three additive tables: `memory_domain_trust`, `memory_url_snapshots`,
  `memory_engine_stats`.
- Optional `memory.database_path` for a dedicated `jiro_memory.db`; the default
  keeps memory in the application database so existing installs lose nothing.
- `tests/test_memory_nexus.py`: 87 tests covering trust, temporal diff,
  consolidation, engine evidence, vectors, extraction, hooks and the REST API.

### Changed
- Version 0.6.0, codename "The Agentic Era".
- Removed the last commercial-tier code: the `jiro_premium` package,
  the legacy `~/.jiro/cloud.json` credential migration, and the "Pro
  subscription" copy in the smart router.
- Bumped the Python, JavaScript and Go SDK manifests to 0.6.0.
- Added a no-cloud import gate (`tests/test_no_cloud_code.py`) so cloud,
  billing and hosted-SaaS dependencies cannot return.
- MCP is now a package (`jiro/mcp/`) and defaults to the stateless
  `2026-07-28` revision: no `initialize`, no `Mcp-Session-Id`, per-request
  `_meta`, `MCP-Protocol-Version`/`Mcp-Method`/`Mcp-Name` validation,
  `server/discover`, `resultType`, and cacheable list results.
- Legacy `2025-11-25`, `2025-03-26` and `2024-11-05` clients keep the
  session-based Streamable HTTP path. `jiro.mcp_http` remains as a
  re-export shim.
- Added the MCP extensions: `tasks/get`/`tasks/update`/`tasks/cancel`,
  `events/list`/`events/poll`/`events/stream`/`events/subscribe`,
  `skills/list`/`skills/get`, and `ui://` HTML app resources. Extensions
  are advertised in `server/discover` and gated on the client capability
  map.
- Shipped six MCP skills (`research`, `social`, `stealth`, `freshness`,
  `citation`, `memory`) as YAML-frontmatter `SKILL.md` documents with
  SHA-256 manifests, served over `skill://jiro/<name>`, `skills/list`,
  and read-only `GET /mcp/skills` endpoints.
- Added MCP OAuth 2026-07-28: protected resource metadata, authorization
  server metadata, CIMD client resolution with SSRF checks, DCR fallback at
  `/oauth/register`, PKCE authorization-code exchange with a built-in
  API-key consent page, and audience-bound JWTs. `401` responses now carry
  `WWW-Authenticate: resource_metadata=...`.
- Added Enterprise-Managed Authorization (EMA): ID-JAG exchange via
  `urn:ietf:params:oauth:grant-type:jwt-bearer` when an OIDC provider is
  configured, advertised with the ID-JAG grant profile.

### Removed
- `jiro_premium/` and its license-gated feature wrappers.

## [0.5.1] - 2026-11-30

### Fixed
- **Fresh installs could not start.** Auth was enabled by default with an empty
  `auth.jwt_secret`, so `jiro serve` refused to start on a clean config. Auth
  now defaults to off on loopback, matching `SECURITY.md` and
  `config.example.yaml`. Set `JIRO_AUTH__ENABLED=true` and a >=32-byte secret
  before exposing the API.
- **`jiro mcp` printed help instead of starting the server.** The server lived
  under `jiro mcp mcp`, while every client config and every doc used `jiro mcp`.
  The no-subcommand form now starts stdio; `jiro mcp setup` and `jiro mcp
  status` still work.
- Docker and Helm set `JIRO_SERVER__INSECURE=true` explicitly for their
  single-user defaults, so the non-loopback guard no longer blocks startup.
- **`jiro serve --config` reached only the CLI, not the app.** The uvicorn
  factory reloaded default settings, so a passed config path and the
  `--host`/`--port` overrides did not apply to the running server. They are now
  propagated to the app.
- **Enabling auth on a fresh database locked out every admin endpoint.**
  `JIRO_ADMIN_KEY` now seeds an admin key whenever no admin key exists, so a
  fresh install is never locked out. It never adds extra admins on restart.

## [0.5.0] - 2026-11-30

Self-hosted only. The cloud product is gone, and so is every code path that
existed to support it: accounts, credits, plan tiers, license tokens and the
hosted proxy endpoint.

### Removed
- **Cloud surface**: `jiro auth login|logout|whoami|status`, device-code flow,
  cloud credential storage, `--cloud` flags on `search` and `scrape`, and the
  `/api/proxy` remote execution path.
- **Billing surface**: `jiro license activate|info|deactivate|validate`, plan
  tiers, per-tier feature gates, `PLAN_LIMITS`, the `/enterprise/*` router and
  `credits_charged` fields on social and smart-search responses.
- **Hosted infrastructure**: PostgreSQL tenancy layer, tenant manager, cloud
  webhook/batch manager and the `jiro://plans` MCP resource.
- **Paid-tier copy** across the README, OpenAPI description and roadmap.
- **Duplicate `/health` route.** `system.py` and `ops.py` both registered
  `/health`; the first won, so the richer handler was dead code. There is now
  one document, and it reports the database, cache, engines and canary.
- **`/health/engines` reachability probe.** It issued a bare GET per engine and
  counted HTTP 200 as healthy — which is exactly what a CAPTCHA wall returns.
  It now reports observed outcomes, with `?probe=true` for a real search probe.

### Added
- **Per-engine success tracking** (`jiro/scraping/health.py`). Every search
  attempt, race racer and probe records an outcome in a rolling 50-sample
  window: success rate, consecutive failures, last error, cooldown.
- **Fallback breaker.** Five consecutive failures demote an engine to the back
  of the fallback order for 300s. It is never removed: if every engine is
  tripped they are all still attempted, and an explicitly requested engine
  keeps its place at the head. One success closes the breaker immediately.
- **Engine canary** (`jiro/scraping/canary.py`). One real query per configured
  engine every 15 minutes, in-process, started and stopped with the server. It
  logs breaker transitions, so a break at 03:00 is visible at 03:15 instead of
  when the first user hits it. Configurable under `health.canary`, disable with
  `JIRO_HEALTH__CANARY__ENABLED=false`.
- `/health`, `/health/engines`, `/engines` and the MCP `list_engines` tool all
  report the same per-engine health block.
- `docs/engine-health.md`.
- **`jiro connect [client]`** — one command configures any of 16 MCP clients,
  with backup and rollback. `jiro connect` with no argument detects every
  installed client.
- `jiro connect --list` and `jiro connect --json`.
- Client ids accept `claude-code`, `Claude Code`, `vs-code` and similar aliases.
- **`POST /context`** (`jiro/context.py`) — search, optionally read the top
  pages, filter by domain/date, and return one cited block under a token
  budget. `fetch_pages=false` uses snippets only. The response reports
  `budget.used`, per-source token counts, and the effective filters.
- **MCP `get_context`** — the same behaviour for agents, returning the block
  as text so it is not duplicated as JSON.
- `docs/context.md`.

### Changed
- `require_feature()` is now an identity dependency. Endpoints no longer check a
  license tier; routers keep the call shape so authorization rules still have a
  single home.
- LLM configuration can no longer be overridden by `X-Trusted-Proxy` /
  `X-LLM-*` headers. One process, one operator configuration.
- `jiro mcp setup --remote` is replaced by `--server URL [--api-key KEY]`, which
  points a client at any Jiro instance you run. There is no vendor endpoint.
- Version bumped to 0.5.0 across the Python package, npm CLI and Python SDK.

### Fixed
- **Startup blocked on a network download.** `jiro/parametric/compress.py`
  called `tiktoken.get_encoding()` at import time, which fetches a BPE file.
  On a slow or filtered connection this added ~138s to every CLI command that
  built the app (`jiro usage`, `jiro search`, `jiro scrape`, tests). The
  tokenizer now loads lazily with a 2s budget and falls back to a chars/4
  estimator for the rest of the process. `create_app` went from 138s to 1.8s.
- `X-Trusted-Proxy: jiro-cloud` could substitute the LLM provider and key on a
  live request. Removed with the rest of the cloud path.
- **OpenCode was configured with a schema it ignores.** Setup wrote
  `mcp.servers.jiro` with a string `command`; current OpenCode reads
  `mcp.jiro` with `type: local` and an argv array. Setup reported success and
  the tools never appeared. Now writes the current shape, supports remote as
  `type: remote`, and refuses to create `opencode.json` next to an existing
  `opencode.jsonc` (which it would shadow).
- **`jiro mcp setup --auto` required `--client`.** The argument was mandatory,
  so the documented auto-detect path exited with a usage error.
- Clients launched with a bare `sys.executable` when `jiro` was not on PATH,
  which started a Python REPL instead of the server. The fallback is now
  `python -m jiro mcp`.
- **`/search` ignored its filter parameters.** `include_domains`,
  `exclude_domains`, `start_date`, `end_date`, `category` and `time_range` were
  accepted and dropped. They are now applied to the response, included in the
  cache key, and reported as `search_metadata.filtered_out`.
- **`search_parallel` crashed when two engines succeeded.** It called
  `dict.get` on `OrganicResult` models while merging. Fixed, and the merged
  result now passes through the same filters.

### Breaking
- `jiro auth` and `jiro license` no longer exist.
- `/v1/pro/*` and `/enterprise/*` are not mounted.
- Social and smart responses no longer include `credits_charged`.
- `POST /mcp` remote setup uses `--server`, not cloud credentials.

## [0.4.0] - 2026-10-22

Query graph, evidence packets, and a durable runtime, plus the performance work
that makes them viable, plus the fixes from a full 8-phase sandbox stress test.

### Added
- **Query graph** (`POST /v1/graph/search`, `jiro graph plan|run`): a planner turns a query into a DAG of SEARCH / FETCH / MERGE / EXTRACT / VERIFY / COMPRESS / SYNTHESIZE nodes and the executor runs it. Dispatch is ready-driven — a node starts when its own parents finish, not when its topological level drains. Timeouts are derived from a rolling per-engine p50/p95 latency window rather than a constant, so `--deadline-ms 0` (the new default) means "derive it".
- **Evidence packets**: results are compressed into claims, each carrying the source spans that support it, so a caller gets citations rather than raw markdown.
- **Engine racing** (`search.race_engines`): a slow request can be duplicated on an alternate engine and the first success wins, with preference order deciding among successes so a faster substitute cannot silently replace the requested engine.
- **Hedging** (`hedge_after_ms`): a SEARCH node whose primary attempt is slow starts a second attempt and takes the first success.
- **MCP handoff protocol**: a task can be handed to another client as a structured envelope rather than a free-text handoff.
- Bounded retries (`scraping.retry_budget_seconds`) so a retry tail cannot extend a request past its caller's patience, and a pooled per-proxy HTTP client.
- Batched research-source writes via `ResearchRepository.add_sources`, replacing one awaited insert per result.
- `benchmarks/setup_artifact.py`, `benchmarks/quality_gate.py`, and the four claim artefacts under `docs/v0.4.0/benchmarks/`.
- `search_metadata.status` now reports fidelity, not just transport. A search that falls back to a substitute engine is `"partial"` instead of `"success"`, so a caller can tell an exact-engine result from a substituted one without inspecting `engine_substituted`. Cached and semantic-cache responses derive it the same way.
- CLI exit code `3` (substituted engine) alongside the existing `0` success / `1` failure / `2` usage error. `jiro search web` prints which engine was requested, which served, and why the requested one was skipped.
- `tests/test_cli_stress_regressions.py` covering the hangs, JSON validity, validation exits, and non-ASCII output.

### Performance

All four 0.4.0 claims are backed by committed artifacts under
`docs/v0.4.0/benchmarks/`. Reproduce with `python benchmarks/report.py`.

- **2x faster on multi-source research** — measured **81.6x** on workload
  `research_5q_10src`, cold cache (p50 2.9s baseline vs 0.04s). The ratio varies
  by run with live-search latency; it was as low as 2.0x across runs, so treat
  81.6x as this machine's measurement, not a floor.
- **3x fewer tokens per verified citation** — measured **59.2x** (7,103 tokens
  per citation raw markdown vs 120 in the evidence packet).
  > **Caveat — quality gate pending.** The non-inferiority gate from
  > `docs/v0.4.0/CLAIMS.md` §3 has not run: it requires 30 LLM-judge runs and 50
  > blind human spot checks. This is a tokens-per-citation measurement, *not* a
  > claim of equivalent answer quality. If the gate fails, the number is
  > withdrawn.
- **Every claim cites a source** — 1.0 (20/20 non-gap claims carry a source).
- **15+ agents, one command** — 15/15 tier-A MCP clients configured and
  verified, each driven through `mcp_setup.setup_client` in a temporary HOME
  with its config read back.

### Changed
- **Exit code `3` is a new, breaking signal**: scripts that treat any non-zero exit as failure will now see substituted searches as failures. That is the intent — the alternative was a silent wrong-index result.
- `POST /search/batch` returns HTTP 502 with `error_code: "batch_failed"` when *every* item fails, instead of HTTP 200 with per-item errors. Partial success still returns 200.
- Pagination fetches its pages concurrently and merges them in page order.

### Fixed
- Scraping retries referenced `_time`, which was never imported, so every search through the HTTP client raised `NameError` and `/search` returned HTTP 500.
- Pagination returned fewer results than requested. `page_size = max(have, 10)` skipped a page whenever the first page came back short, so `num=9` returned 6.
- `jiro keys list` and `jiro usage` no longer hang forever. `_admin_key_required()` prompted on stdin, and the `stdin.isatty()` guard is unreliable on Windows (it reports a tty even with stdin redirected). Both now exit `2` with an actionable message.
- Non-ASCII queries no longer crash with `UnicodeEncodeError`. `stdout`/`stderr` are reconfigured to UTF-8 at startup, and Rich is constructed with `legacy_windows=False` so it stops writing through the ANSI code page (cp1252). Affected CJK, Cyrillic, Arabic, and emoji.
- `jiro doctor` no longer reports "No internet connectivity" on a working connection. The check probed only `8.8.8.8:80`; networks that block that one endpoint but nothing else failed the check. It now probes several endpoints and downgrades to a warning, naming what failed.
- `jiro doctor`'s encoding check tests what `stdout` can actually encode rather than trusting `PYTHONIOENCODING`, which said "OK" while the console crashed on non-ASCII.
- `--json` output is valid JSON again. It was printed through Rich, which word-wraps long lines and inserted real newlines inside string values, so `json.loads` failed on any long result. Payloads now go straight to `stdout`, and warnings go to `stderr` so stdout stays parseable.
- `--engine <unknown>` exits `2` with the list of valid engines instead of returning an empty result set and exiting `0`.
- `jiro scrape ""` exits `2` instead of silently searching for the empty string.
- Scrape requests pass an explicit per-request timeout. On the `curl_cffi` path the timeout came only from the session, so an origin that never responded hung the caller indefinitely (observed: `httpbin.org/delay/15` past 30s).
- Engines named in config that have no registered parser are dropped with a warning. A stale name such as `mock` was previously advertised as available at startup and then failed every request with a 422. Also removed the `mock` special-case from the MCP engine allowlist, which disagreed with the registry.
- The `StarletteDeprecationWarning` about `httpx` no longer pollutes stderr on every command that spins up the in-process app.

## [0.3.3] - 2026-10-02

### Added
- **Real result pagination**: `SearchOrchestrator._paginate()` walks successive SERP pages on the same engine, so `num` above a single page (~10 rows) now returns the requested count instead of silently serving 3 results. Bounded by `search.pagination.max_pages` (default 5) and deduped by link.
- `BaseEngine.supports_pagination` flag, opt-in per engine. Enabled for Google (`start`), Bing (`first`), and Baidu (`pn`) — the engines whose upstream request actually accepts a page offset.
- **Live engine health probes**: `SearchOrchestrator.probe_engine()` issues a real search request per engine, so rate limits, bot walls, and parse regressions surface as failures instead of reporting every engine healthy because its module imported. `health_check(live=True)` is now the default; `live=False` keeps the cheap instantiation-only mode.
- Liveness and readiness probes (`GET /health/live`, `GET /health/ready`) for orchestrators and for the jiro-web status page.
- Expanded MCP tool surface with structured input validation (see `tests/test_mcp_tool_fixes.py`).

### Changed
- **Honest engine attribution**: `search_metadata` now always carries `engine_requested` and `engine_substituted`, so a caller can never mistake a fallback engine for the one it asked for. Applied to fresh results, exact cache hits, and semantic cache hits.
- Short pages are disclosed instead of hidden: `requested_num`, `truncated`, `pagination_supported`, and `pages_fetched` are reported when fewer results than requested are available.
- Unified `0.3.3` version across the CLI banner, dashboard, OpenAPI spec, npm package, and the Python/JavaScript/Go SDKs.

### Fixed
- Server startup fails fast with an actionable error when `auth.jwt_secret` is empty but auth is enabled (set `JIRO_AUTH__JWT_SECRET` to 32+ random bytes, or `JIRO_JWT_SECRET` via config interpolation).
- `jiro ai` no longer passes the removed `timeout` kwarg to Starlette's `TestClient`; per-request timeout now uses `backend_options={"timeout": ...}`.
- `_heal_file_lock()` no longer shadows the module-level `os` import.

## [0.3.1] - 2026-09-26

### Added
- Official package alignment across the CLI, JavaScript SDK, Python SDK, and Cloud API at `0.3.1`.
- **Auto-heal update system** (`heal_pip_install()`, `_kill_jiro_exe()`, `_is_winerror_32()`) in `self_healing.py` for automatic WinError 32 recovery during pip upgrades.
- Built-in engine plugin auto-registration for arXiv, GitHub, Google Scholar, Hacker News, Reddit, and Wikipedia.
- Cloud pricing endpoint and synchronized credit actions for search, scrape, AI, agent, MCP, and AEO feed operations.
- CI workflow: pytest (non-network tests) + pip-audit + gitleaks on every push.
- Release guard tests for social normalizers and the curl response adapter (15 tests).

### Changed
- Hardened internal authentication, API-key ownership checks, WAF query normalization, and circuit-breaker failure handling.
- Improved async session validation and Firebase realtime token refresh across web authentication flows.
- Updated CLI auth, dashboard navigation, favicon branding, and public documentation for the completed release.
- Test suite runs on pytest 9.1.1 / pytest-asyncio 1.4.0 (835 tests).
- **Windows update path**: `.bat` updater now force-kills `jiro.exe` via `taskkill /F /IM jiro.exe` before pip install, with retry loop and exponential backoff (up to 5 attempts).

### Fixed
- **WinError 32 on pip upgrade**: `jiro.exe` no longer blocks `pip install --upgrade jirosearch`. The updater kills the running process and retries automatically with exponential backoff.
- Device authorization now resolves the Firestore user document before issuing API keys.
- Local Firestore emulator flows no longer report an unconfigured server.
- Cloud credit revocation, malformed request handling, and metrics shutdown paths are safe and consistent.
- `normalize_profile` no longer raises `AttributeError` on `SocialProfile` objects (type defaults to `profile`); dict results from scrapers pass through unchanged.
- `_CurlResponseAdapter` provides `raise_for_status()` and `json()` for httpx-compatible scraping paths.

## [0.3.0] - 2026-09-15

### Added
- **RFC 8628 Device Code Flow**: CLI authenticates via browser. Works everywhere — SSH, Docker, headless servers.
- **Encrypted Credential Storage**: AES-256-GCM with machine-derived PBKDF2 key. No plaintext on disk.
- **Self-Hosted 3-Tier Pricing**:
  - **Free**: 100 RPM, 10K RPD
  - **Pro**: 500 RPM, 100K RPD, AI search
  - **Enterprise**: 1,000 RPM, 1M RPD, white-label
- **HMAC-SHA256 License Validation**: Offline-first, hardware-bound, no server needed after activation.
- **CLI License Commands**: `jiro license activate`, `info`, `deactivate`, `validate`
- **Device Code Polling Rate-Limited** per RFC 8628.
- License keys hardware-bound, max 3 devices, with 24-hour grace period for renewal.

### Bug Fixes
- Fixed `jose importJwk` breaking middleware auth.
- Fixed admin pages snake_case vs camelCase.
- Fixed device auth API key creation in Firestore.
- Fixed pricing data YAML inconsistencies.

### Security
- Device code polling rate-limited per RFC 8628.
- License keys hardware-bound, max 3 devices.
- 24-hour grace period for license renewal.

## [0.2.15] - 2026-09-10

### 🚀 THE COMPLETE RELEASE - Everything from v0.2.13, v0.2.14, and v0.2.15 combined

### Added

#### Stealth & Anti-Bot Engine (v0.2.13)
- **TLS/JA3 Fingerprint Rotation**: Browser impersonation with 20+ profiles (Chrome, Firefox, Safari, Edge, Tor)
- **Behavioral Simulation**: Randomized timing, mouse movements, scroll patterns
- **curl-cffi Integration**: Native TLS fingerprint spoofing

#### Real-time Streaming (v0.2.13)
- **WebSocket Endpoints**: `/ws/search`, `/ws/search/stream`, `/ws/monitor`
- **Connection Manager**: Track and manage active WebSocket connections
- **SSE Streaming**: Server-Sent Events for real-time search results

#### Search Enhancements (v0.2.13)
- **Parallel Search**: Multi-engine search with `--parallel` flag
- **Configurable Engines**: `--engines` flag to control concurrent engine count (max 5)
- **Interactive Mode**: `jiro search -i` for continuous search loop

#### CLI Improvements (v0.2.13)
- **Benchmark Command**: `jiro bench` for performance testing with statistics
- **Search Query Auto-Scrape**: `jiro scrape "query"` searches then scrapes top result
- **Auto-HTTPS**: Auto-prepend `https://` for bare domains
- **Windows Unicode Fix**: cp1252 compatible output on Windows

#### Enterprise Features (v0.2.14)
- **Rate Limiting**: Sliding window rate limiter with per-second, per-minute, per-hour, per-day limits
- **Usage Quotas**: Monthly quotas for searches, scrapes, and AI queries
- **Tier-based Limits**: Free, Pro, and Enterprise tiers with different limits
- **Rate Limit Headers**: X-RateLimit-* headers in API responses

#### Plugin System (v0.2.14)
- **Plugin Base Classes**: SearchEnginePlugin, ScraperPlugin, AIProviderPlugin
- **Plugin Registry**: Register, unregister, and discover plugins
- **Plugin Discovery**: Auto-discover plugins from a directory
- **Plugin Hooks**: Event-based hook system for plugin communication

#### Advanced Caching (v0.2.14)
- **Memory Cache**: LRU/LFU in-memory caching with analytics
- **Cache Analytics**: Hit rate, miss rate, eviction count, memory usage
- **Cache Strategies**: LRU, LFU, TTL, Write-through
- **Cache Keys**: SHA-256 based key generation

#### Multi-language SDKs (v0.2.14)
- **Python SDK**: Synchronous and async clients with full API coverage
- **JavaScript/TypeScript SDK**: Browser and Node.js compatible client
- **Go SDK**: Idiomatic Go client with functional options

#### Monitoring & Observability (v0.2.15)
- **Metrics Registry**: Prometheus-compatible metrics collection
- **Request Tracing**: Correlation IDs with span tracking
- **Health Checks**: Liveness and readiness probes
- **Performance Metrics**: Counters, gauges, histograms with statistics

#### Export/Import (v0.2.15)
- **Search Export**: Export results to JSON, CSV, Markdown, YAML
- **Config Export**: Backup and restore configurations
- **Backup Manager**: Create and restore system backups

#### Scheduled Searches (v0.2.15)
- **Cron Scheduling**: Cron-like schedule expressions
- **Recurring Jobs**: Create, pause, resume, delete scheduled searches
- **Notifications**: Email and webhook notifications on results

#### Search History (v0.2.15)
- **History Tracking**: Record all searches with timestamps
- **History Query**: Search by text, engine, time range, user
- **Analytics**: Popular queries, time distribution, cache hit rate

#### Batch Operations (v0.2.15)
- **Batch Search**: Execute multiple searches concurrently
- **Batch Scrape**: Scrape multiple URLs in parallel
- **Mixed Operations**: Combine search and scrape in one batch
- **Progress Tracking**: Real-time progress and result aggregation

### Changed
- Version bumped to 0.2.15 - The Complete Release
- Improved DNS error messages with hostname and cause
- CLI commands bypass auth for easier local usage
- Custom favicon from logo

### Fixed
- Schema field shadowing in `StructuredExtractRequest`
- curl-cffi impersonation profiles updated to supported versions
- Windows Unicode encoding crash in CLI output (cp1252 compatibility)

## [0.2.1] - 2026-09-03

### Security

- **CRITICAL**: Auth now enabled by default (was disabled, exposing all endpoints)
- **CRITICAL**: Removed hardcoded PostgreSQL credentials from default config
- **CRITICAL**: CORS origins now empty by default (was `["*"]`)
- **HIGH**: Removed API key support from query strings (header-only auth now)
- **HIGH**: Sanitized all error messages to prevent information leakage
- **HIGH**: JWT secret validation improved with better error messages
- **HIGH**: Nitter URL now defaults to HTTPS
- **MEDIUM**: Added proper database connection cleanup in ProManager
- **MEDIUM**: Improved logging for security-critical operations

### Changed

- Authentication is now enabled by default for all new installations
- API keys must be sent via `X-API-Key` header or `Authorization: Bearer` header
- Query parameter authentication (`?api_key=...`) is disabled by default
- Error responses now return generic messages; full details logged server-side only

### Fixed

- Indentation error in MCP server tool implementations
- Database connection leak in ProManager singleton

## [0.2.0] - 2026-09-03

### Added

#### Phase 1: Search Intelligence
- Hybrid search combining keyword, semantic, and freshness signals
- Cross-encoder reranking with configurable models
- Semantic embeddings for vector similarity search
- Relevance scoring with multi-signal ranking
- Search filters (domain include/exclude, time range, category)
- Highlight extraction for query-aware snippets
- Answer synthesis from search results
- Multi-query expansion for complex topics

#### Phase 2: Social Scraping (12 Platforms)
- Reddit (posts, comments, subreddits)
- Hacker News (stories, comments)
- YouTube (videos, channels, playlists)
- Bluesky (posts, profiles)
- Twitter/X (tweets, profiles, threads)
- Threads (posts, profiles)
- Instagram (posts, stories, profiles)
- TikTok (videos, profiles)
- LinkedIn (posts, profiles, companies)
- Facebook (posts, profiles, groups)
- Telegram (messages, channels, groups)
- Pinterest (pins, boards)

#### Phase 3: Advanced Features
- Structured data extraction with JSON schema
- Intent classification (16 intent types)
- Smart search with auto-routing
- Enhanced plugin system (5 types: engine, search, datasource, extractor, social)
- 6 new engine plugins (Scholar, arXiv, GitHub, Wikipedia, HN, Reddit)
- 6 search plugins (reranker, deduplicator, domain filter, freshness boost, source authority, snippet enricher)
- 3 datasource plugins (SEC filings, clinical trials, patents)

#### Phase 4: Pro Tier
- 4-tier plan system (Free, Starter, Pro, Enterprise)
- API key authentication with tiered access
- Rate limiting (token bucket per API key)
- Quota management (daily request limits)
- Usage tracking and analytics
- Pro router with management endpoints

#### Phase 5: Production Ready
- Docker support (Dockerfile + docker-compose.yml)
- Kubernetes Helm chart
- OpenAPI 3.1 specification
- SDK generation scripts (Python, TypeScript, Go)
- Web UI dashboard (Alpine.js + Tailwind)
- Comprehensive documentation
- Security audit and hardening

### Changed

- Version bumped from 0.1.2 to 0.2.0
- Enhanced MCP server with 12 tools (was 3)
- Improved error handling across all endpoints

### Fixed

- Various edge cases in search engine parsers
- Rate limiter memory leaks on long-running instances
- Cache invalidation race conditions

## [0.1.2] - 2026-08-15

### Added
- Initial release with 9 search engines
- Basic scraping with markdown extraction
- MCP server support
- SQLite caching
- API key authentication

### Fixed
- Various parser bugs
- Memory leaks in HTTP client