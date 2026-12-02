<div align="center">

<img src="assets/logo-mark.png" width="96" alt="Jiro logo" />

# Jiro

**Agentic Search AI.** Self-hosted search, scraping and cited answers for agents.

**9 search engines · 12 social platforms · 26 MCP tools · one MIT-licensed API**

[![CI](https://github.com/DevAnimecx/jiro/actions/workflows/ci.yml/badge.svg)](https://github.com/DevAnimecx/jiro/actions/workflows/ci.yml)
[![CodeQL](https://github.com/DevAnimecx/jiro/actions/workflows/codeql.yml/badge.svg)](https://github.com/DevAnimecx/jiro/actions/workflows/codeql.yml)
[![PyPI](https://img.shields.io/pypi/v/jirosearch.svg)](https://pypi.org/project/jirosearch/)
[![Downloads](https://img.shields.io/pypi/dm/jirosearch.svg)](https://pypi.org/project/jirosearch/)
[![Python](https://img.shields.io/pypi/pyversions/jirosearch.svg)](https://pypi.org/project/jirosearch/)
[![License: MIT](https://img.shields.io/badge/license-MIT-22c55e.svg)](LICENSE)
[![Container](https://img.shields.io/badge/ghcr.io-jiro-2496ed)](https://github.com/DevAnimecx/jiro/pkgs/container/jiro)

[Quick start](#quick-start) · [Docs](docs/README.md) · [Agent](docs/agent.md) · [MCP](docs/mcp.md) · [Code Mode](docs/codemode.md) · [MCP Apps](docs/mcp-apps.md) · [Agent-to-agent](docs/a2a.md) · [Web queries](docs/web_query.md) · [Trust graph](docs/trust.md) · [Live monitoring](docs/watch.md) · [Self-healing scrapers](docs/heal.md) · [AEO/GEO guide](docs/answer-engine-visibility.md) · [Comparisons](docs/comparisons/serpapi.md) · [Changelog](CHANGELOG.md)

</div>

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

| | Jiro | Typical search API |
|---|:---:|---|
| Runs on your infrastructure | **Yes** | No |
| Price | **$0, MIT** | Usage-based |
| Search engines | **9** | Usually 1-3 |
| Social platforms | **12** | Rare |
| Cited evidence, not just links | **Yes** | No |
| One-command cited research | **Yes** | No |
| Scrapers repair themselves | **Yes** | No |
| MCP server for agents | **26 tools** | Rare |
| Data leaves your network | **No** | Yes |
| Query graphs with gap reporting | **Yes** | No |

## Quick start

```bash
pip install jirosearch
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

## One command research

The shortest path from a question to a cited comparison table:

```bash
jiro agent "Research the top 5 competitors to JiroSearch. For each: pricing, features, GitHub stars, last update. Cite all sources."
```

It discovers the entities, searches and reads the sources, quotes a value for
each cell, flags disagreements, writes `jiro_research/<slug>.md` and `.json`,
stores an episode, and records trust evidence. The same question on the next run
returns the saved report in under a second. No model is required; `--json` gives
the machine-readable report, `--no-llm` proves the offline path.

See [docs/agent.md](docs/agent.md) for the pipeline, flags and limits.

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
jiro connect            # writes each client's config, with backup and rollback
jiro setup --uninstall --client cursor
```

Manual config:

```json
{
  "mcpServers": {
    "jiro": { "command": "jiro", "args": ["mcp"] }
  }
}
```

<details>
<summary><strong>All 26 MCP tools</strong></summary>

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
| `dashboard` | Interactive MCP Apps panel: engines, threads, cache, trust |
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
  server/routers/    FastAPI endpoints (81 routes)
  graph/             Query graph: planner, executor, operators, evidence packets
  search/            Hybrid ranking, query expansion, reranking
  scraping/          9 engines, stealth client, 12 social platforms
  runtime/           Durable task execution, leases, recovery
  context.py         Budgeted context assembly (POST /context)
  mcp.py             MCP server (26 tools)
  dashboard.py       Local dashboard
```

## Comparisons

| | Jiro | SerpAPI | Tavily | ScraperAPI |
|---|:---:|:---:|:---:|:---:|
| Self-hosted | **Yes** | No | No | No |
| License | **MIT** | Proprietary | Proprietary | Proprietary |
| Search engines | **9** | Google + others | 1 | No search |
| Social platforms | **12** | No | No | No |
| Cited evidence packets | **Yes** | No | Partial | No |
| MCP server | **26 tools** | No | Yes | No |
| Price | **$0** | Usage-based | Usage-based | Usage-based |

More detail: [vs SerpAPI](docs/comparisons/serpapi.md) · [vs ScraperAPI](docs/comparisons/scraperapi.md).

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
SerpAPI returns links from Google and friends. Jiro searches 9 engines, reads the pages, and returns
claims with resolvable source ids, plus social scraping and a 25-tool MCP server, all self-hosted.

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
