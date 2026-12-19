# Jiro vs ScraperAPI

A practical note comparing approaches to **web data extraction**.

This page keeps only claims that are verifiable in Jiro's repository.
ScraperAPI's features, MCP support, limits and pricing change on ScraperAPI's
schedule, so they are not asserted here. Verify current details in the
[ScraperAPI documentation](https://docs.scraperapi.com/).

## Jiro facts

| Fact | Where to verify |
|------|-----------------|
| MIT license | [LICENSE](../../LICENSE) |
| Self-hosted; bring your own proxies or run without them | `jiro/config.py`, `jiro/scraping/` |
| 9 search engines | `jiro/scraping/engine_catalog.py` |
| 12 social platforms | `jiro/scraping/social_catalog.py` |
| Universal scraper: markdown, text, HTML or JSON | `jiro/scraping/`, `POST /scrape` |
| Agentic research | `POST /ai/search`, `POST /ai/agent` |
| MCP server | 29 tools in the default profile (`jiro/ai/tools.py`) |
| Structured extraction | JSON-LD, recipes and JSON Schema (`jiro/scraping/`, `search_structured`) |
| AI-agent tooling | Function-calling schemas, LangChain/LlamaIndex integration |
| Query graphs and cited evidence packets | `POST /v1/graph/search`, `jiro ask --verified` |

## When Jiro may fit

- You need search + scrape + AI research in one API.
- You want MCP or function-calling schemas for agents.
- You must self-host for data residency.
- You want no per-query billing and MIT terms.

## When a hosted scraping API may fit

- You prefer a managed proxy pool and do not want to run infrastructure.
- You need a vendor SLA or support contract.
- Your workload depends on the vendor's current proxy network and plan terms.

Check ScraperAPI's current capabilities and pricing in the
[ScraperAPI documentation](https://docs.scraperapi.com/) before deciding.

See also: [vs SerpAPI](serpapi.md) · [vs Bright Data](bright-data.md) · [vs Tavily](tavily.md)
