# Jiro vs Bright Data

A practical note for teams considering a **self-hosted search/scrape stack**
alongside a proxy or data-collection provider.

This page keeps only claims that are verifiable in Jiro's repository. Bright
Data's features, MCP support, limits and pricing change on Bright Data's
schedule, so they are not asserted here. Verify current details in the
[Bright Data documentation](https://docs.brightdata.com/).

## Jiro facts

| Fact | Where to verify |
|------|-----------------|
| MIT license | [LICENSE](../../LICENSE) |
| Self-hosted, air-gap-friendly process | Run `jiro serve` from this repository |
| 9 search engines | `jiro/scraping/engine_catalog.py` |
| 12 social platforms | `jiro/scraping/social_catalog.py` |
| Universal scraper: markdown, text, HTML or JSON | `jiro/scraping/`, `POST /scrape` |
| Agentic research and cited evidence packets | `POST /ai/search`, `POST /v1/graph/search`, `POST /ask` |
| MCP server | 29 tools in the default profile (`jiro/ai/tools.py`) |
| Bring-your-own proxy support | `scraping.proxy` configuration in `jiro/config.py` |
| Query graphs and gap reports | `POST /v1/graph/search`, `search_graph` |

## When Jiro may fit

- You need search, reading, citations and memory in one self-hosted stack.
- You want MCP or function-calling schemas for agents.
- You must keep queries, caches and audit logs in your own environment.
- You want no per-query fee for the Jiro software itself.

## When a managed data provider may fit

- You need a managed proxy or data-collection network.
- You prefer a vendor SLA and support contract.
- Your workload depends on the vendor's current network and pricing.

Check Bright Data's current capabilities and pricing in the
[Bright Data documentation](https://docs.brightdata.com/) before deciding.

## Official sources

- SerpAPI: https://serpapi.com/
- Tavily: https://docs.tavily.com/
- ScraperAPI: https://docs.scraperapi.com/
- Firecrawl: https://docs.firecrawl.dev/
- Crawl4AI: https://docs.crawl4ai.com/
- Bright Data: https://docs.brightdata.com/

See also: [vs SerpAPI](serpapi.md) · [vs ScraperAPI](scraperapi.md)
