# Web Search API Market — historical snapshot

> **Historical internal snapshot (2026-10-22, Jiro 0.4.0 era).** Superseded by Jiro
> 0.6.3 (9 search engines, 12 social platforms, 29 MCP tools, MIT). The original
> document ranked 15 tools using vendor pages fetched on that date and Jiro 0.4.0
> measurements. Competitor figures are removed from this repository: vendor features,
> pricing and terms change, so verify them at each vendor's official page.

## Jiro 0.6.3 facts (verified in this repository)

- 9 search engines: `jiro/scraping/engine_catalog.py` (`BUILTIN_ENGINE_NAMES`)
- 12 social platforms: `jiro/scraping/social_catalog.py` (`SOCIAL_PLATFORMS`)
- 29 MCP tools in the default profile, 6 in `--profile minimal`: `jiro.ai.tools.mcp_tools()`
- MIT licence, self-hosted, $0 software; the operator pays for infrastructure and any
  optional proxies
- benchmark harness: `jiro bench` and `benchmarks/`; methodology and limits in
  `benchmarks/standard/README.md` and `benchmarks/standard/comparison.md`

## Verify vendors at the source

These links are the primary sources for checking current vendor features, MCP support,
terms and pricing:

- [Brave Search API](https://brave.com/search/api/)
- [Exa pricing](https://exa.ai/pricing)
- [Tavily pricing](https://www.tavily.com/pricing) and [API credits](https://docs.tavily.com/documentation/api-credits)
- [Firecrawl docs](https://docs.firecrawl.dev/) and [pricing](https://www.firecrawl.dev/pricing)
- [SerpAPI pricing](https://serpapi.com/pricing)
- [Perplexity API pricing](https://docs.perplexity.ai/getting-started/pricing)
- [Parallel pricing](https://parallel.ai/pricing)
- [Linkup pricing](https://www.linkup.so/pricing)
- [Bright Data docs](https://docs.brightdata.com/)
- [ScrapingBee pricing](https://www.scrapingbee.com/pricing/)
- [Algolia pricing](https://www.algolia.com/pricing)
- [Meilisearch pricing](https://www.meilisearch.com/pricing)
- [Typesense Cloud](https://cloud.typesense.org/)
- [Google Custom Search JSON API overview](https://developers.google.com/custom-search/v1/overview)
- [Microsoft Bing Search API retirement notice](https://learn.microsoft.com/en-us/lifecycle/announcements/bing-search-api-retirement)
- [SearXNG documentation](https://docs.searxng.org/)
