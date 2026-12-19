# FAQ

## Product

**What is Jiro?**
A self-hosted search and agent platform. It searches 9 engines and 12 social
platforms, reads pages, answers a question with a cited table in one command,
remembers what it learned, and exposes all of it over HTTP and MCP.

**Is it really free?**
Yes. MIT license, every feature, no account, no quota from us. You pay for the
machine, and for any proxies you add.

**Is there a cloud version?**
No. There is no hosted endpoint, no billing, no license server and no plan tier.
The code that used to support them was deleted, and a test fails if those
dependencies return.

**Who is it for?**
Agents that need the open web: research assistants, coding agents, competitive
monitoring, AEO/GEO measurement, and RAG pipelines that need citations rather
than a blob of text.

## Search

**Do I need Google/Bing/SerpAPI keys?**
No. Jiro scrapes the engines directly. There are no per-query fees.

**Why did I get results from a different engine?**
The requested engine was blocked, rate-limited or returned irrelevant content,
and Jiro fell back. The response says so: `search_metadata.engine_requested`,
`engine_substituted` and `skipped_engines`. It never silently presents a
fallback as the requested engine.

**Google keeps returning 429.**
Search engines can return 429s, CAPTCHAs or blocks depending on your IP, query and
volume. Jiro records fallback in `search_metadata` and lets you retry with
`engine: auto` or another engine. Per-engine block rates are not published yet.
Proxy configuration lives under `scraping.proxy`; see [performance.md](performance.md)
for circuit-breaker settings.

**How fresh are results?**
Whatever the engine serves. `fresh: true` bypasses Jiro's cache; it cannot make
an engine index a page sooner. `time_range` maps to the engine's own filter.

**Can I search only some domains?**
Yes: `include_domains`, `exclude_domains`, `start_date`, `end_date` and
`time_range` are applied, included in the cache key, and counted in
`search_metadata.filtered_out`.

## Agent

**Does `jiro agent` need an LLM?**
No. Without a model it uses deterministic extraction and an extractive answer.
A BYOK key or local Ollama improves entity choice and prose. `--no-llm` proves
the offline path.

**Can the model invent a source?**
No. The model may propose a cell, but a cell without a real source id from a
page the run fetched or read is dropped. Every citation resolves to a URL in the
report.

**Why did the second run return instantly?**
It matched a stored episode whose artifact still exists. That is the memory
cache. `--fresh` forces a new run.

**Where are reports saved?**
`jiro_research/<slug>.md` and `.json` in the working directory, plus an episode
in the database.

## Memory and privacy

**What is stored?**
Episodes (query, outcome, timing, artifact refs), semantic facts, URL snapshots,
engine statistics, per-domain trust, threads, watches, heal patches, A2A peers,
API keys and the cache. All in `db.path`.

**Does anything leave my machine?**
Only the requests needed to search and fetch the pages you ask for. There is no
telemetry, no analytics call, no license check. If you configure a model, the
prompt goes to that provider; local Ollama keeps it local.

**How do I delete everything?**
`POST /memory/forget` hard-deletes memories, trust, snapshots, engine stats and
vectors, and returns a verification block. `jiro memory forget` does the same
from the CLI. Deleting `jiro.db` removes all state.

**Can I run it on multiple nodes?**
No. SQLite is the supported backend and one writer is the supported shape. The
Helm chart runs one replica for this reason. Agent-to-agent delegation is how you
spread work across machines, not a shared database.

## MCP

**Which protocol revision?**
`2026-07-28` by default: stateless, no handshake, no `Mcp-Session-Id`. Legacy
`2025-11-25`, `2025-03-26` and `2024-11-05` clients still negotiate a session.

**Why does my client get a 400?**
It sent neither `MCP-Protocol-Version` nor `params._meta` version, or the two
disagree, or `Mcp-Method` does not match the JSON-RPC method. Jiro rejects an
ambiguous request instead of guessing.

**How many tools?**
29 in the default `full` profile (6 in `minimal`), including `dashboard`,
`web_query`, `research_thread`, `ask`, `verify` and `collections`. Six skills
are served over `skill://jiro/<name>`.

**Does it work in Claude Desktop / Cursor / OpenCode / Codex?**
Yes. `jiro connect` configures 16 clients with backup and rollback, or point the
client at `jiro mcp` manually.

## Operations

**How big is the image?**
Under 500 MB, enforced in CI by `scripts/check_image_size.py`. Alpine, non-root,
no browser in the default image.

**How do I get a browser for JS pages?**
Build a derived image with the `browser` extra (Playwright). The default image
does not include it, which is what keeps it small and the cold start short.

**How do I back up?**
`sqlite3 jiro.db ".backup '/backup/jiro.db'"`. Do not `cp` a live database. See
[deployment.md](deployment.md).

**How do I upgrade?**
`pip install --upgrade jirosearch`; additive migrations run on startup. Read
[upgrade.md](upgrade.md) first if you are coming from 0.5.x.

**Something is slow.**
Run `jiro bench --limit 5` to separate engine time from Jiro overhead. The
offline gates in `tests/test_performance.py` bound Jiro's own overhead: cache
hits p95 < 50 ms, page-fetch overhead p95 < 2 s.

## Development

**Which Python?**
3.11 and newer. CI runs 3.11 and 3.12.

**How do I run the tests?**
`python -m pytest -q -m "not network and not integration"`. Network tests are
`-m network`; live engine tests are `tests/test_live_engines.py`.

**Can I add an engine?**
Yes. `jiro/plugins/` and `docs/` describe the engine interface; a plugin is a
class with `name`, `types`, `search()` and a parser. Open a PR with a fixture
test.
