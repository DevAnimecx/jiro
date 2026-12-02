# Jiro vs Tavily

A practical comparison for teams choosing a **search API for AI agents**.

## Feature comparison

| Feature | **Jiro (MIT, self-hosted)** | **Tavily** |
|---------|-----------------------------|------------|
| Hosting | Self-hosted, one container | Hosted API |
| Web search | 9 engines, direct scraping | Managed search backend |
| Scrape a URL | Yes | Yes |
| Cited answer with a comparison table | `jiro agent "..."`, sources on every cell | Search + extract API |
| Memory of past runs | Yes: episodes, facts, snapshots | No, stateless per request |
| Watches / change diffs | Yes | No |
| Trust graph per domain | Yes | No |
| Social platforms | 12 (Reddit, X, HN, ...) | No |
| MCP server | 26 tools, stateless 2026-07-28 | Yes |
| Data leaves your network | Only the requests you make | Yes, to their cloud |
| License | MIT | Proprietary |
| Cost | $0 + your infrastructure | Usage-based credits |

## What is genuinely different

- **Ownership.** Tavily is a managed service; your queries and results pass
  through their infrastructure. Jiro runs on your machine and stores state in a
  SQLite file you control.
- **Depth of the agent loop.** Jiro's `jiro agent` runs recall, discovery,
  planning, parallel search, page fetch, extraction, validation, synthesis and
  memory in one command, with a deterministic path that needs no model.
- **State.** Jiro keeps episodes, facts and URL snapshots, so repeat questions
  are cheap and changes are visible. Tavily is stateless.
- **Ops.** Tavily has no infrastructure to run. Jiro is one process, but it is
  yours to run, back up and monitor.

## When to choose Jiro

- Data residency or air-gapped operation matters.
- You want no per-query billing and MIT terms.
- You want memory, watches and trust alongside search.
- You want to tune engines, proxies and extraction yourself.

## When Tavily may fit

- You would rather not run any infrastructure.
- You want a managed search backend with a support contract.
- Your volume is low and predictable enough that credits are simple.

## Honest limits

Tavily's managed backend is tuned and operated for you; Jiro's engine scraping
can be challenged by Google from a datacenter IP, which is why proxies and
engine fallback exist. Jiro's answer quality without an LLM is extractive, not
generative.

## Cost

Tavily is usage-based; check current pricing before budgeting. Jiro is $0 plus
the machine and any proxies. Neither number includes engineering time.

See also: [vs SerpAPI](serpapi.md) · [vs Firecrawl](firecrawl.md) ·
[vs ScraperAPI](scraperapi.md)
