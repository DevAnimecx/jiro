# Where to play: low-competition, high-willingness-to-pay fields

> **Historical internal memo (2026-10-22, Jiro 0.4.0 era).** Superseded by Jiro 0.6.3
> (9 search engines, 12 social platforms, 29 MCP tools, MIT). Retained as strategy
> context only. Competitor features, pricing and terms are not asserted here; verify
> any vendor's current details at its official page.

## Original thesis

The memo filtered opportunities by legal necessity, defensibility, existing Jiro
subsystems, and willingness to pay. It identified two dated openings:

1. **EU AI Act retrieval provenance.** Article 12 (record-keeping) requires high-risk AI
   systems to technically allow automatic event logging. For the systems described in
   the memo, the listed minimum includes the reference database checked and the input
   data that led to a match. Article 19 sets a retention period of at least six months.
   Primary sources: [Article 12](https://artificialintelligenceact.eu/article/12/),
   [Article 19](https://artificialintelligenceact.eu/article/19/),
   [implementation timeline](https://artificialintelligenceact.eu/implementation-timeline/)
   (updated 2026-08-31).
2. **Google Custom Search JSON API migration.** Google's
   [overview page](https://developers.google.com/custom-search/v1/overview) states the
   API is closed to new customers and existing customers can use it until 1 January
   2027. Jiro's `/search` endpoint returns structured results; check Google's page for
   current terms.

## Why a self-hosted provenance layer is different

Jiro is MIT licensed, self-hosted, combines open-web search with private local
collections, and keeps its SQLite data and hash-chained provenance ledger on the
operator's hardware (`jiro/audit_chain.py`, `jiro/collections/`). Hosted services set
their own logging, retention and sub-processor terms; buyers with audit requirements
should read each vendor's current terms at the source.

## Jiro 0.6.3 capabilities (verified in this repository)

- 9 search engines (`jiro/scraping/engine_catalog.py`)
- 12 social platforms (`jiro/scraping/social_catalog.py`)
- 29 MCP tools, 6 in `--profile minimal` (`jiro/ai/tools.py`)
- receipts and verification (`jiro/receipts/`, `jiro/verification/`)
- private collections (`jiro/collections/`)
- query graphs and budgeted context (`jiro/graph/`, `jiro/context.py`)
- runtime tasks and memory (`jiro/runtime/`, `jiro/memory/`)

## Caveats carried forward from the memo

- Enterprise and public-sector sales cycles are long; legal deadlines do not shorten
  procurement.
- Jiro does not provide legal certification or act as a notified body. Compliance
  questions belong with counsel.

## Historical ideas considered and rejected

Out-indexing incumbents, competing on lowest search-API price, selling an MCP tool
marketplace, and selling a generic “AI research assistant” were rejected in the original
memo as poor strategic fits for a self-hosted, MIT-licensed project.

## Vendor information

Verify current features, MCP support, terms and pricing at each vendor's official site:
[SerpAPI](https://serpapi.com/pricing) ·
[Brave Search API](https://brave.com/search/api/) ·
[Tavily](https://www.tavily.com/pricing) ·
[Exa](https://exa.ai/pricing) ·
[Firecrawl](https://docs.firecrawl.dev/) ·
[Crawl4AI](https://docs.crawl4ai.com/) ·
[Bright Data](https://docs.brightdata.com/) ·
[ScraperAPI](https://docs.scraperapi.com/)

**Related primary sources:** [Google CSE overview](https://developers.google.com/custom-search/v1/overview) ·
[EU AI Act Article 12](https://artificialintelligenceact.eu/article/12/) ·
[Article 19](https://artificialintelligenceact.eu/article/19/) ·
[implementation timeline](https://artificialintelligenceact.eu/implementation-timeline/).
