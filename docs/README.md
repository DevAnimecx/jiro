# Jiro Documentation

Jiro is a **self-hosted, MIT-licensed search API and web scraping platform** for
AI agents. It aggregates **9 search engines** and **12 social platforms** behind
one HTTP API, adds a **query graph engine** that returns claims with resolvable
source ids, and ships a **29-tool MCP server**.

There is no hosted service, no credit system and no account. Everything runs on
your machine or your server.

## Start here

| Guide | What it covers |
|-------|----------------|
| [Install and quick start](../README.md#quick-start) | `pip install jirosearch`, `jiro serve`, first request |
| [Receipts, Collections & Workbench](receipts.md) | Verified answers with receipts, private collections, offline Workbench, provenance ledger, audit packs, MCP profiles, CSE migration |
| [Setup](setup.md) | Config, environment overrides, auth, Docker, Helm, upgrade, troubleshooting |
| [API reference](api.md) | Route map, search/scrape/context/graph/memory/threads, errors |
| [One-command research](agent.md) | `jiro agent "..."`: table, citations, saved report, memory cache |
| [MCP Integration](mcp.md) | Connect Claude Desktop, Claude Code, Cursor, OpenCode, Codex, Zed, Cline and more |
| [Code Mode](codemode.md) | Generate Python/JS stubs and run agent code in the sandbox |
| [Agent-to-agent](a2a.md) | Register peers, delegate tasks by role, keep provenance |
| [MCP Apps dashboard](mcp-apps.md) | An interactive panel inside Claude, VS Code and other MCP Apps hosts |
| [Shaped Context](context.md) | `POST /context`: search, read and fit a token budget |
| [Web Queries](web_query.md) | `web_query`: SQL-like facts with freshness, trust and domain filters |
| [Trust Graph](trust.md) | Source reputation, corroboration edges, ranked reports and manual overrides |
| [Research Threads](threads.md) | Durable, steerable, resumable research: CLI, REST and MCP Tasks |
| [Live Web Monitoring](watch.md) | Durable URL, topic and social watches with diffs and MCP event alerts |
| [Self-Healing Scrapers](heal.md) | Detect a broken selector, repair it, validate and hot-patch |
| [Answer Engine Visibility](answer-engine-visibility.md) | AEO, GEO and AIO: measure brand mentions and citations across engines |
| [Engine Health](engine-health.md) | Per-engine success rates, the fallback breaker and the canary |
| [Performance and container](performance.md) | Latency budgets, SQLite cache, proxy circuit breaker, < 500 MB image gate |
| [Benchmarks](benchmarks.md) | `jiro bench`: 100 published queries, percentiles, cache hits, citations |
| [Compliance & Responsible Use](compliance.md) | robots.txt, ToS tracking, audit logs, GDPR notes |
| [Roadmap](ROADMAP.md) | What ships next, and what is deliberately not planned |
| [vs SerpAPI](comparisons/serpapi.md) | Jiro facts and official vendor links |
| [vs ScraperAPI](comparisons/scraperapi.md) | Jiro facts and official vendor links |
| [vs Bright Data](comparisons/bright-data.md) | Jiro facts and official vendor links |
| [vs Firecrawl](comparisons/firecrawl.md) | Jiro facts and official vendor links |
| [vs Crawl4AI](comparisons/crawl4ai.md) | Jiro facts and official vendor links |
| [vs Tavily](comparisons/tavily.md) | Jiro facts and official vendor links |
| [Deep Research Agent Tutorial](tutorials/deep-research-agent.md) | Build an agent with Jiro + Claude (MCP) |
| [v0.4.0 Master Plan](v0.4.0/MASTER_PLAN.md) | Historical design record for the information layer |
| [v0.4.0 Claims](v0.4.0/CLAIMS.md) | Historical benchmark definitions |

## What is Jiro?

Jiro scrapes Google, Bing, Brave, DuckDuckGo, YouTube, Amazon, eBay, Yandex and
Baidu directly, caches results locally in SQLite, and exposes them through an
HTTP API plus an MCP server. It is **MIT-licensed** and designed to be
self-hosted.

- `POST /ask`: verified answer with an evidence packet and claim-level receipts.
- `POST /verify`: verify a claim, a stored packet, or an audit pack zip.
- `/collections/*`: private local collections indexed with SQLite FTS5/BM25.
- `/provenance/*`: hash-chained ledger, JSONL/A12 exports and audit packs.
- `/workbench`: offline-first Workbench UI served by the same process.
- `POST /search` and `GET /search`: structured results from 9 engines.
- `POST /context`: cited web text that fits a token budget.
- `POST /v1/graph/search`: claim-level evidence packets.
- `POST /scrape`: markdown, text, HTML or schema-guided JSON.
- `/social/*`: normalized social search and scraping.
- `/tasks`: durable background work with cancellation and recovery.

## Why self-host a search API?

- **No per-query vendor bill** - you pay for the machine, not each request.
- **Data sovereignty** - queries and results stay on your infrastructure.
- **Agent-native** - MCP, function calling, SDKs and cited context.
- **Compliance-ready** - robots.txt handling, ToS acknowledgments and audit logs.
- **No feature gates** - every engine, every scraper, MIT.

## Next steps

```bash
pip install jirosearch
jiro up        # API, docs and Workbench at http://localhost:8000/workbench
```

Open `http://localhost:8000/docs` for the interactive API reference. For agent
setup, run `jiro connect` (or `jiro connect --profile minimal`).

Machine-readable summaries live in [`llms.txt`](../llms.txt) and
[`llms-full.txt`](../llms-full.txt).
