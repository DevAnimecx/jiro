<div align="center">

<img src="assets/logo-mark.png" width="96" alt="Jiro logo" />

# Jiro

**Agentic Search AI.** Self-hosted search, scraping and cited answers for agents.

**9 search engines · 12 social platforms · 29 MCP tools · one MIT-licensed API**

**v0.6.3 "Receipts"** - search the web and your own files. Every answer has receipts. Runs on your hardware.

[![CI](https://github.com/DevAnimecx/jiro/actions/workflows/ci.yml/badge.svg)](https://github.com/DevAnimecx/jiro/actions/workflows/ci.yml)
[![CodeQL](https://github.com/DevAnimecx/jiro/actions/workflows/codeql.yml/badge.svg)](https://github.com/DevAnimecx/jiro/actions/workflows/codeql.yml)
[![PyPI](https://img.shields.io/pypi/v/jirosearch.svg)](https://pypi.org/project/jirosearch/)
[![Downloads](https://img.shields.io/pypi/dm/jirosearch.svg)](https://pypi.org/project/jirosearch/)
[![Python](https://img.shields.io/pypi/pyversions/jirosearch.svg)](https://pypi.org/project/jirosearch/)
[![License: MIT](https://img.shields.io/badge/license-MIT-22c55e.svg)](LICENSE)
[![Container](https://img.shields.io/badge/ghcr.io-jiro-2496ed)](https://github.com/DevAnimecx/jiro/pkgs/container/jiro)

[Quick start](#30-seconds) · [Receipts](docs/receipts.md) · [Docs](docs/README.md) · [Agent](docs/agent.md) · [MCP](docs/mcp.md) · [Code Mode](docs/codemode.md) · [MCP Apps](docs/mcp-apps.md) · [Agent-to-agent](docs/a2a.md) · [Web queries](docs/web_query.md) · [Trust graph](docs/trust.md) · [Live monitoring](docs/watch.md) · [Self-healing scrapers](docs/heal.md) · [Benchmarks](docs/benchmarks.md) · [Performance](docs/performance.md) · [AEO/GEO guide](docs/answer-engine-visibility.md) · [Comparisons](docs/comparisons/serpapi.md) · [Changelog](CHANGELOG.md)

</div>

---

## 30 seconds

```bash
pip install jirosearch && jiro agent "compare the top 3 vector databases: license, language, GitHub stars"
```

```text
Jiro agent
────────────────────────────────────────────────────────────
Across 8 cited sources, 3 entities were compared:

 Entity   license    language   GitHub stars
 Qdrant   Apache-2.0 Rust       24k [1][2]
 Milvus   Apache-2.0 Go         31k [3][4]
 Weaviate BSD-3      Go         13k [5][6]

Sources
  [1] Qdrant - GitHub  https://github.com/qdrant/qdrant
  [2] Qdrant docs     https://qdrant.tech/documentation/
  ...

3 entities · 8 cited sources · 3.41s
Saved markdown: jiro_research/compare-the-top-3-vector-...md
Memory episode: mem_...
```

No account, no API key, no cloud. Jiro searched, read the pages, quoted a value
per cell, cited every source it actually fetched, and saved the report. Ask the
same question again and it returns from memory in under a second.

What just happened: `agent` → discover → plan → parallel search → fetch →
deterministic extraction → optional BYOK/Ollama synthesis → episodic + semantic
memory → trust evidence. See [docs/agent.md](docs/agent.md).

## What is new in 0.6.3

- **Receipts** - `jiro ask "..." --verified` and `POST /ask` return an evidence
  packet where each claim carries an exact quote span, source URL, fetch time,
  snapshot SHA-256 hash, engine requested vs served, and disagreement flags.
  Unsupported claims are marked `unsupported`; when nothing supports the answer
  Jiro refuses with `insufficient_evidence` instead of guessing.
- **Collections** - private local search over registered folders and URLs with
  SQLite FTS5 and BM25 ranking. `jiro collections create/ingest/search`, or use
  the Workbench; hits are always labeled `private` and stay on your machine.
- **Workbench** - `jiro up` serves an offline-first, self-contained web UI at
  `/workbench` for Ask, Search, Collections, provenance and engine health. No
  CDN, no Node build, strict same-origin CSP.
- **Provenance ledger and audit packs** - every retrieval, verification and
  ingest is hash-chained in SQLite with triggers that refuse updates/deletes.
  `jiro audit export` and `jiro audit pack` produce portable exports and a
  verifiable zip (`jiro audit verify pack.zip`).
- **Distribution and migration** - `jiro connect --profile minimal` exposes only
  the verified-answer MCP tools (`search`, `get_context`, `scrape`, `ask`,
  `verify`, `collections`), and `jiro migrate cse` scans a project for Google
  Custom Search Engine usage and translates CSE query parameters to Jiro.

Full list: [RELEASE_NOTES.md](RELEASE_NOTES.md) and
[CHANGELOG.md](CHANGELOG.md).

---

## What is Jiro?

Jiro is an open-source, self-hosted search API for AI agents. It scrapes **9 search engines**
and **12 social platforms**, reads the pages it finds, and returns either structured SERPs or a
**cited evidence packet** where every claim points at the source that supports it.

It runs on your machine or your server. There is no hosted endpoint, no credit system, no plan
tier, and no account. The whole product is MIT licensed.

```text
your agent -> Jiro -> Google, Bing, Brave, DuckDuckGo, YouTube, Amazon, eBay, Yandex, Baidu
                    -> Reddit, X, LinkedIn, TikTok, Instagram, Facebook, Threads, HN, ...
                    -> cited context, evidence packets, normalized social data
```

## Why Jiro

| Jiro capability | What ships in this repository |
|---|---|
| Self-hosted | Runs on your machine or server; no hosted Jiro endpoint or account |
| License and price | MIT, $0; you pay only for your own infrastructure and optional proxies |
| Search engines | 9: Google, Bing, Brave, DuckDuckGo, YouTube, Amazon, eBay, Yandex, Baidu |
| Social platforms | 12 normalized scrapers |
| Verified answers | `jiro ask "..." --verified` returns claim-level receipts (`jiro.receipts/v1`) |
| One-command cited research | `jiro agent "..."` |
| Self-healing scrapers | Extraction recipes are repaired when a page breaks them |
| MCP server for agents | 29 tools in the default profile; 6 in `--profile minimal` |
| Query graphs with gap reporting | `search_graph`, `plan_search` and `/v1/graph/search` evidence packets |

## Quick start

```bash
pip install jirosearch

jiro                                   # home screen: status and next steps
jiro up                                # Workbench + API at http://127.0.0.1:8000/workbench
jiro search "latest AI research"       # 9 engines, one command
jiro search                            # interactive: history, completion, live toolbar
jiro agent "compare vector databases"  # cited report, saved to memory
jiro ask "When was Python released?" --verified   # verified answer + receipts
```

Search output is a scannable card with clickable links. Add `--copy` to put the top
URL on your clipboard, `--open` to open it, or `--json` for scripts. `jiro engines`
lists every engine and the result types it supports.

Verified answers and private collections:

```bash
jiro ask "When was Python first released?" --verified        # evidence packet
jiro ask "What is our launch codename?" --scope collection   # private docs only
jiro verify "Python was created by Guido van Rossum." --scope web
jiro collections create "Notes"
jiro collections ingest col_abc123 root://docs/launch.md
jiro collections search "codename"
jiro audit pack --out audit.zip && jiro audit verify audit.zip
```

See [docs/receipts.md](docs/receipts.md) for the packet schema, refusal rules,
Collections, Workbench, provenance ledger and audit packs.

Prefer HTTP? Start the server and call the API:

```bash
jiro serve
```

```bash
curl -X POST http://localhost:8000/search \
  -H "Content-Type: application/json" \
  -d '{"q": "latest AI research", "engine": "google", "num": 5}'
```

Connect an agent in one command:

```bash
jiro connect            # detect every installed MCP client
jiro connect cursor     # or name one of 16 clients
jiro connect --list
```

Jiro binds to `127.0.0.1` with auth off by default. Before exposing it to a network, set
`JIRO_AUTH__ENABLED=true` and a >=32-byte `JIRO_AUTH__JWT_SECRET`. On a fresh database, set
`JIRO_ADMIN_KEY` once so the first admin key exists:

```bash
export JIRO_ADMIN_KEY="jsk_$(openssl rand -hex 32)"
jiro keys create --name ci
jiro serve --host 0.0.0.0
```

## Sourced answers

A search API returns links. Jiro can also run a **query graph**: plan the research shape, execute
nodes in parallel, and return an evidence packet with claim-level citations.

```bash
curl -X POST http://localhost:8000/v1/graph/search \
  -H "Content-Type: application/json" \
  -d '{"query": "compare vector databases", "fetch_top": 3, "max_tokens": 2000}'
```

```json
{
  "graph_id": "g_8f2c1a",
  "intent": "comparison",
  "status": "ok",
  "engine_attribution": { "google": 2, "bing": 1 },
  "budget": { "requests_used": 5, "nodes_used": 9, "tokens_used": 1780 },
  "packet": {
    "claims": [
      { "id": "c1", "text": "Qdrant is written in Rust.", "source_ids": ["s2"] }
    ],
    "sources": [{ "id": "s2", "url": "https://qdrant.tech/documentation/" }],
    "contradictions": []
  }
}
```

- Every claim resolves against `packet.sources[]`; unresolved claims are flagged.
- `plan_search` / `/v1/graph/plan` validates a graph without touching the network.
- `gaps[]` records which branch failed and why instead of hiding it.
- `session_handoff` packages a finished run for the next agent.

## Receipts: answers with evidence

`POST /ask` (and `jiro ask "..." --verified`) returns a **receipt-backed evidence
packet** instead of an ungrounded answer. Every supported claim carries a quote
that appears verbatim in the fetched page text or private collection snapshot:

```json
{
  "schema": "jiro.receipts/v1",
  "status": "verified",
  "answer": "Python was created by Guido van Rossum [1] and first released in 1991 [1].",
  "claims": [
    {
      "id": "clm_...",
      "text": "Python was created by Guido van Rossum.",
      "status": "verified",
      "receipt": {
        "url": "https://example.com/python",
        "quote": "Python was created by Guido van Rossum",
        "quote_start": 24, "quote_end": 61,
        "snapshot_hash": "b3f1...",
        "source_label": "web",
        "fetched": true
      }
    }
  ],
  "counts": { "claims": 1, "verified": 1, "partial": 0, "unsupported": 0 },
  "packet_hash": "9c02..."
}
```

- Claims are marked `verified`, `partial` (snippet-only or conflicting sources)
  or `unsupported`.
- Numeric and negation disagreements across sources are flagged in
  `flags`/`disagreements` and downgrade the packet rather than hiding the conflict.
- If nothing supports the answer, the packet is still stored and sealed, with
  `status: "insufficient_evidence"` and a first-class `refusal`.
- `jiro verify` (or `POST /verify`) re-verifies a stored packet, a single claim,
  an arbitrary claim, or an audit pack zip.
- Snapshots are hashed (SHA-256) and kept locally, so quotes can be re-checked
  offline later.

## Shaped context

`POST /context` searches, optionally reads the top pages, filters by domain and date, and returns
one cited block that fits a token budget.

```bash
curl -X POST http://localhost:8000/context \
  -H "Content-Type: application/json" \
  -d '{"query": "EU AI Act obligations for deployers",
       "token_budget": 2500, "fresh_days": 90,
       "include_domains": ["europa.eu"]}'
```

```json
{
  "context": "[1] AI Act ...\nhttps://...\n\nDeployers must ...",
  "sources": [{"title": "AI Act", "url": "https://...", "tokens": 412, "fetched": true}],
  "budget": {"requested": 2500, "used": 2331, "remaining": 169}
}
```

The MCP tool `get_context` takes the same arguments. Set `fetch_pages: false` to use snippets only.

## Built for AEO, GEO and AIO

Answer engines cite the open web. Jiro gives you the raw material those systems see: multi-engine
SERPs, page text, and source ids you can measure over time.

Use it to:

- **Track share of voice** for a brand across 9 engines.
- **Find the pages AI answers cite** for a question set.
- **Measure competitor citations** before and after a content change.
- **Feed RAG and agent workflows** with budgeted, cited context.

The repository ships a working starter:

```bash
python examples/aeo_visibility.py "acme analytics" \
  --domains acme.com --engines google,bing,brave --json
```

It reports, per engine: result count, brand mentions, owned-domain results, and the top cited URLs.
Read the full playbook in [docs/answer-engine-visibility.md](docs/answer-engine-visibility.md).

> Scope note: Jiro measures the open web sources that answer engines draw from. It does not call
> ChatGPT, Perplexity or Google AI Overviews private APIs, and it does not claim to.

## Search engines

| Engine | Type | Engine | Type |
|---|---|---|---|
| Google | Web | YouTube | Video |
| Bing | Web | Amazon | Shopping |
| Brave | Web | eBay | Shopping |
| DuckDuckGo | Web | Yandex | Web |
| Baidu | Web | | |

## Social platforms

Reddit · X/Twitter · YouTube · LinkedIn · TikTok · Instagram · Facebook · Threads · Hacker News ·
Bluesky · Telegram · Pinterest

## MCP integration

Works with Claude Desktop, Claude Code, Cursor, OpenCode, Codex, VS Code, Zed, Cline and more.

```bash
jiro connect                              # writes each client's config, with backup and rollback
jiro connect cursor --profile minimal     # only verified-answer tools: ask, verify, collections, ...
jiro setup --uninstall --client cursor
```

The `minimal` MCP profile exposes only `search`, `get_context`, `scrape`, `ask`,
`verify` and `collections`; other tools return `INVALID_PARAMS` listing the
available set. `--profile full` (the default) exposes all 29 tools.

Manual config:

```json
{
  "mcpServers": {
    "jiro": { "command": "jiro", "args": ["mcp"] }
  }
}
```

<details>
<summary><strong>All 29 MCP tools</strong></summary>

| Tool | What it does |
|------|--------------|
| `search` | Search across 9 engines |
| `get_context` | Search and shape the web to a token budget |
| `scrape` | Scrape a URL to markdown |
| `smart_classify` | Classify search intent |
| `compare_engines` | Compare results across engines |
| `list_engines` | List available engines |
| `list_social_platforms` | List social platforms |
| `monitor_status` | Health and metrics |
| `health_check` | Live engine probes |
| `cache_stats` | Cache statistics |
| `task_submit` | Submit a background task |
| `task_status` | Poll a task |
| `task_cancel` | Cancel a task |
| `plan_search` | Plan a query graph, dry run |
| `ai_search` | AI research with citations |
| `search_hybrid` | Hybrid multi-signal search |
| `search_structured` | Structured data extraction |
| `social_scrape` | Scrape a social profile or post |
| `social_search` | Search social platforms |
| `social_batch` | Batch scrape URLs |
| `smart_search` | Intent-aware routing |
| `search_graph` | Execute a query graph, return the evidence packet |
| `web_query` | Query the web like a database with SQL-like filters |
| `research_thread` | Create, steer and collect a persistent research thread |
| `dashboard` | Interactive MCP Apps panel: engines, threads, cache, trust, receipts |
| `ask` | Verified answer with evidence packet and receipts |
| `verify` | Re-verify a stored packet, a claim, or an audit pack |
| `collections` | Create, ingest, list and search private local collections |
| `session_handoff` | Package a run as a brief for another agent |

</details>

## SDKs

```python
# pip install jiro-sdk
from jiro_sdk import JiroClient

client = JiroClient(base_url="http://localhost:8000", api_key="optional")
results = client.search("python web scraping")
run = client.search_graph("compare vector databases", fetch_top=3)
```

```javascript
// npm install jiro-sdk
import { JiroClient } from "jiro-sdk";

const client = new JiroClient({ baseUrl: "http://localhost:8000" });
const run = await client.searchGraph("compare vector databases", { fetchTop: 3 });
```

```go
// go get github.com/DevAnimecx/jiro/sdk/go
client := jiro.NewClient(jiro.WithBaseURL("http://localhost:8000"))
run, _ := client.GraphSearch("compare vector databases", &jiro.GraphOptions{FetchTop: 3}, false)
```

## Benchmarks

The benchmark ships with the product, so you can check the claims instead of
trusting them.

```bash
jiro serve &
jiro bench                       # 100 standard queries, 2 passes
jiro bench --json --out bench.json
```

Published run (2026-12-20; Jiro 0.6.3 `fcc8dd3`; Python 3.14.3; Windows 11;
local network; fresh SQLite cache): [raw JSON](benchmarks/standard/results/2026-12-20-windows.json) ·
[generated summary](benchmarks/standard/results/2026-12-20-windows.md).

| Metric | Value |
|--------|-------|
| Backend | http |
| Queries | 100 |
| Passes | 2 |
| Concurrency | 4 |
| Requests | 200 |
| Errors | 30 |
| p50 | 769.3 ms |
| p95 | 9588.8 ms |
| p99 | 10456.8 ms |
| Cache hit rate | 81.0% |
| Avg citations | 4.8 |
| Accuracy | 55.3% |
| Cost | $0.00 |
| Elapsed | 215.5 s |

One run on one network, with failures kept in the report: 30 of 200 requests
returned HTTP 502 after every engine in the fallback chain failed. Latency
percentiles use the 170 successful requests only. Accuracy is the share of
successful requests whose expected domain appeared in the top 5 URLs; it is a
domain-match signal, not a human relevance score.

Pass 1 forces a fresh search; pass 2 measures the SQLite cache. The query set is
published at `benchmarks/standard/queries.json`. Rerun `jiro bench` on your
network and keep the raw JSON; there is no invented Crawl4AI/Firecrawl row, and
`benchmarks/standard/comparison.md` explains why no competitor row is published.
See [docs/benchmarks.md](docs/benchmarks.md) and
[docs/performance.md](docs/performance.md).

## Deploy

```bash
pip install jirosearch && jiro serve        # local
docker compose up -d                        # Docker
helm install jiro ./helm                    # Kubernetes
```

The container image is published to
`ghcr.io/devanimecx/jiro`. The compose file and Helm chart are in this repository. There is no
hosted option and no license server.

The image is Alpine, runs as a non-root user, ships no browser and is gated
below 500 MB (`scripts/check_image_size.py`). Cache, memory, trust, threads and
watches all live in one SQLite file: no Redis, no Postgres, no sidecar.

## Architecture

```text
jiro/
  agent/             One-command research: plan, extract, render, remember
  bench/             100-query benchmark harness (jiro bench)
  memory/            Episodic, semantic, temporal, procedural, trust
  threads/           Durable research threads with steering and resume
  watch/             URL/topic/social watches, diffs, alerts
  heal/              Self-healing scrapers with validation and rollback
  trust/             Trust graph, signals, overrides
  query/             SQL-like web queries (web_query)
  a2a/               Agent-to-agent delegation and peer registry
  codemode/          Python/JS stubs and the language-level sandbox
  receipts/          Verified answers, evidence packets, claims, provenance ledger
  collections/       Private local collections: registered roots, FTS5/BM25
  workbench/         Offline-first Workbench UI served at /workbench
  server/routers/    FastAPI endpoints (132 routes)
  graph/             Query graph: planner, executor, operators, evidence packets
  search/            Hybrid ranking, query expansion, reranking
  scraping/          9 engines, stealth client, 12 social platforms
  runtime/           Durable task execution, leases, recovery
  context.py         Budgeted context assembly (POST /context)
  mcp/               MCP server: 29 tools, skills, apps, extensions
  dashboard.py       Local dashboard for humans
```

## Comparisons

Jiro's own numbers are verifiable in this tree: 9 engines in
`jiro/scraping/engine_catalog.py`, 12 platforms in
`jiro/scraping/social_catalog.py`, 29 tools from
`jiro.ai.tools.mcp_tools()`, and MIT in `LICENSE`.

This README does not publish competitor feature or pricing cells. Vendor plans,
licenses and MCP support change, and a negative claim can become false without a
change here. Check the vendor's own documentation before choosing, then compare
against the Jiro facts you can run locally.

Official vendor docs: [SerpAPI](https://serpapi.com/) · [Tavily](https://docs.tavily.com/) · [ScraperAPI](https://docs.scraperapi.com/) · [Firecrawl](https://docs.firecrawl.dev/) · [Crawl4AI](https://docs.crawl4ai.com/) · [Bright Data](https://docs.brightdata.com/)

Jiro comparison notes (Jiro facts plus vendor links, no competitor grid):
[vs SerpAPI](docs/comparisons/serpapi.md) · [vs Tavily](docs/comparisons/tavily.md) · [vs Firecrawl](docs/comparisons/firecrawl.md) · [vs Crawl4AI](docs/comparisons/crawl4ai.md) · [vs ScraperAPI](docs/comparisons/scraperapi.md) · [vs Bright Data](docs/comparisons/bright-data.md).

## FAQ

**What is Jiro?**
A self-hosted search and scraping API for AI agents. It aggregates 9 engines and 12 social
platforms, reads pages, and returns structured results or cited evidence packets.

**Is Jiro really free?**
Yes. MIT license, every feature, no account and no request quota from us. You pay for the machine
you run it on and any proxies you add.

**Do I need API keys for the search engines?**
No. Jiro scrapes the engines directly. There are no Google, Bing or SerpAPI keys to buy.

**Does it work with Claude, Cursor and other MCP clients?**
Yes. `jiro connect` configures 16 clients, backs up their configs, and supports rollback.

**Can Jiro track AI answer engines?**
It measures the open web sources that answer engines cite: SERPs, page text and citations. It does
not access private AI answer APIs, and it does not claim to.

**What about Google CAPTCHAs?**
From datacenter IPs Google will challenge some requests. Jiro reports substitution and falls back
to other engines. Add a residential proxy if Google reliability matters to you.

**How is this different from SerpAPI?**
SerpAPI is a separate hosted search API; check [serpapi.com](https://serpapi.com/) for current coverage,
MCP support and pricing. Jiro is self-hosted, searches 9 engines, reads pages, and returns claims
with resolvable source ids, plus social scraping and a 29-tool MCP server.

**Can I search my own files and notes?**
Yes. Register folders with `collections.roots` (or `JIRO_COLLECTION_ROOTS`), ingest files, URLs or
text into a private collection, and ask with `--scope collection` (or `both`). Every hit and claim
is labeled `private` and nothing leaves your machine.

**What makes a Jiro answer "verified"?**
Each claim in a `jiro.receipts/v1` packet must match an exact quote span in a hashed snapshot of
fetched page text or private collection content. Claims that only match a snippet are `partial`;
claims with no supporting quote are `unsupported`; if no claim can be supported, Jiro refuses with
`insufficient_evidence` instead of answering.

**Which Python versions are supported?**
Python 3.11 and newer.

## Community

- [GitHub Discussions](https://github.com/DevAnimecx/jiro/discussions) - questions and ideas
- [Issues](https://github.com/DevAnimecx/jiro/issues) - bugs and feature requests
- [Contributing](CONTRIBUTING.md) - setup, tests and PR rules
- [Security policy](SECURITY.md) - private vulnerability reporting

If Jiro saves you a vendor bill, a star helps other people find it.

## License

MIT. Use it commercially, privately, or inside a product. See [LICENSE](LICENSE).

---

<div align="center">

Built by [Blackvault Technology](https://github.com/DevAnimecx).

</div>
