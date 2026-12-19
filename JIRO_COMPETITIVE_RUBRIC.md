# Jiro capability rubric — historical snapshot

> **Historical internal snapshot (2026-10-22, Jiro 0.4.0 era).** Superseded by Jiro
> 0.6.3 (9 search engines, 12 social platforms, 29 MCP tools, MIT). The original
> document compared Jiro 0.4.0 with third-party tools using vendor pages fetched on
> that date. Competitor columns are removed from this repository: they are not
> maintained, and vendor features, pricing and terms must be verified at each vendor's
> official page.

## Jiro 0.6.3 facts (verified in this repository)

| Capability | Jiro 0.6.3 | Where verifiable |
|---|---|---|
| Search engines | 9 | `jiro/scraping/engine_catalog.py` (`BUILTIN_ENGINE_NAMES`) |
| Social platforms | 12 | `jiro/scraping/social_catalog.py` (`SOCIAL_PLATFORMS`) |
| MCP server | 29 tools; 6 in `--profile minimal` | `jiro/ai/tools.py` (`mcp_tools()`, `MCP_MINIMAL_TOOLS`) |
| Licence | MIT | `LICENSE` |
| Deployment | Self-hosted, SQLite file | `pyproject.toml`, `jiro/db.py` |
| Receipts / verification | Claim-level evidence packets and `insufficient_evidence` refusal | `jiro/receipts/`, `jiro/verification/` |
| Provenance ledger | Hash-chained audit ledger | `jiro/audit_chain.py` |
| Structured extraction | CSS/JSONPath recipes, JSON-LD, JSON Schema | `jiro/recipes.py`, `jiro/extract.py`, `jiro/structured.py` |
| Self-healing | Scraper health, repair and rollback | `jiro/heal/` |
| Monitoring | URL/topic/social watches | `jiro/watch/` |

Search quality and per-engine reliability are measured through the benchmark harness in
`jiro/bench/` and `benchmarks/`; do not claim a number that has not been generated from
committed raw output.

## Verify vendors at the source

Check each vendor's own documentation for current features, MCP support, limits, terms
and pricing:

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
- [SearXNG documentation](https://docs.searxng.org/)

**Historical Jiro measurements:** the 2026-10-22 stress-test observations are recorded in
`JIRO_STRESS_REPORT_20261021_232449.md`; they describe the 0.4.0 era and are not current
0.6.3 claims.
