# Jiro vs Tavily

A practical note for teams choosing a **search API for AI agents**.

This page keeps only claims that are verifiable in Jiro's repository. Tavily's
features, limits and pricing change on Tavily's schedule, so they are not
asserted here. Verify current details in the
[Tavily documentation](https://docs.tavily.com/).

## Jiro facts

| Fact | Where to verify |
|------|-----------------|
| MIT license | [LICENSE](../../LICENSE) |
| Self-hosted, one local service; state stays in your SQLite file | Run `jiro serve` from this repository |
| 9 search engines, direct scraping with fallback | `jiro/scraping/engine_catalog.py` |
| 12 social platforms | `jiro/scraping/social_catalog.py` |
| 29 MCP tools, stateless `2026-07-28` default | `jiro/ai/tools.py`, `jiro/mcp/` |
| Verified answers with claim-level receipts | `jiro/receipts/`, `POST /ask` |
| Durable memory, watches and query graphs | `jiro/memory/`, `jiro/watch/`, `jiro/graph/` |
| Cost | $0 for the software, plus your machine and optional proxies |

## What is genuinely different

- **Ownership.** Jiro runs on your machine and stores state in a SQLite file you
  control. You choose which engines, proxies and pages it contacts.
- **Agent loop.** `jiro agent` runs recall, discovery, planning, page fetch,
  extraction, validation, synthesis and memory in one command, with a
  deterministic path that needs no model.
- **State.** Jiro keeps episodes, facts and URL snapshots, so repeat questions
  can reuse stored work and page changes remain visible.
- **Operations.** Jiro is one process you run, back up and monitor.

## When Jiro may fit

- Data residency or air-gapped operation matters.
- You want no per-query billing and MIT terms.
- You want memory, watches and trust alongside search.
- You want to tune engines, proxies and extraction yourself.

## When a managed search API may fit

- You would rather not run any infrastructure.
- You want a vendor-operated backend and support contract.
- Your volume is low and predictable enough that credits are simple.

Check Tavily's current capabilities and pricing in the
[Tavily documentation](https://docs.tavily.com/) before deciding.

## Honest limits

Jiro's engine scraping can be challenged by Google from a datacenter IP, which
is why proxies and engine fallback exist. Jiro's answer quality without an LLM
is extractive, not generative.

See also: [vs SerpAPI](serpapi.md) · [vs Firecrawl](firecrawl.md) · [vs ScraperAPI](scraperapi.md)
