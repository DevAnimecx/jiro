# How Jiro can become #1 by 2027

> **Historical internal memo (2026-10-22, Jiro 0.4.0 era).** Superseded by Jiro 0.6.3
> (9 search engines, 12 social platforms, 29 MCP tools, MIT). Retained as strategy
> context only. Competitor features, pricing and terms are not asserted here; verify
> any vendor's current details at its official page.

**The premise.** Jiro is a self-hosted search API that queries public search engines and
can also search private local collections. It does not own a web index, so the original
memo argued it should not compete on out-indexing incumbents. The differentiated ground
it can own is verifiable, self-hosted retrieval: provenance, citations, explicit refusal,
and local control.

**Jiro 0.6.3 facts (verified in this repository):**

- 9 search engines in `jiro/scraping/engine_catalog.py` (`BUILTIN_ENGINE_NAMES`)
- 12 social platforms in `jiro/scraping/social_catalog.py` (`SOCIAL_PLATFORMS`)
- 29 MCP tools (6 in `--profile minimal`) from `jiro.ai.tools.mcp_tools()`
- claim-level receipts, source snapshots and `insufficient_evidence` refusals in
  `jiro/receipts/` and `jiro/verification/`
- private local collections, budgeted context and query graphs in `jiro/collections/`,
  `jiro/context.py` and `jiro/graph/`
- MIT licence, self-hosted, $0 software; the operator pays for infrastructure and any
  optional proxies

**Original strategic moves (historical proposals, not current claims):**

1. **Migration surface.** Keep a stable `/search` response shape so callers can move from
   another search API without rewriting their result parser. Verify any vendor's current
   API and terms directly.
2. **“Verified Sources.”** Make claim-level receipts, resolvable source snapshots and
   explicit refusal the headline capability.
3. **MCP distribution.** Publish the MCP server where agent clients discover and connect
   to tools; `jiro connect` configures 16 clients.
4. **Self-hosted TCO.** Publish reproducible cost and reliability measurements instead of
   competitor price comparisons. Link each vendor's pricing page rather than restating
   rates that change.

**What the memo said was still needed:** reproducible benchmarks, measured engine
reliability, and a low-friction trial path. Those are tracked in `docs/ROADMAP.md` and
`benchmarks/`. Old figures from the 0.4.0 era are not current claims.

**Vendor information:** verify current features, MCP support, terms and pricing at each
vendor's official site:
[SerpAPI](https://serpapi.com/pricing) ·
[Brave Search API](https://brave.com/search/api/) ·
[Tavily](https://www.tavily.com/pricing) ·
[Exa](https://exa.ai/pricing) ·
[Firecrawl](https://docs.firecrawl.dev/) ·
[Crawl4AI](https://docs.crawl4ai.com/) ·
[Bright Data](https://docs.brightdata.com/) ·
[ScraperAPI](https://docs.scraperapi.com/)

**Related primary source:** [Google Custom Search JSON API overview](https://developers.google.com/custom-search/v1/overview)
(Google's page states the API is closed to new customers and existing customers can use
it until 1 January 2027; re-check the page for current terms).
