# Jiro vs Firecrawl

A practical comparison for teams choosing between a **hosted scraping API** and a
**self-hosted search + agent platform**.

## Feature comparison

| Feature | **Jiro (MIT, self-hosted)** | **Firecrawl** |
|---------|-----------------------------|---------------|
| Web search across engines | Yes, 9 engines | Yes |
| Scrape a URL to markdown | Yes | Yes |
| Crawl a site | Basic (follow links) | Yes, first-class |
| Structured extraction | Recipes, CSS/XPath | Yes, schema-guided |
| Self-hosted | Yes | Yes (AGPL self-host), hosted API is the default |
| Storage | One SQLite file you own | Your infrastructure or their cloud |
| Memory of past runs | Yes: episodes, facts, snapshots | No |
| Watches / change diffs | Yes | No |
| Self-healing scrapers | Yes | No |
| Cited research in one command | `jiro agent "..."` | No |
| MCP server | 26 tools, 2026-07-28 | Partial |
| Agent-to-agent delegation | Yes | No |
| License | MIT | AGPL-3.0 (self-host) |
| Cost | $0 + your infrastructure | Credits or your infrastructure |

## What is genuinely different

- **Search vs fetch.** Firecrawl starts from a URL or a query it maps to URLs.
  Jiro starts from a question: it searches 9 engines, picks sources, reads them,
  extracts values, and cites what it read. If you already know the URL,
  Firecrawl's crawler is more mature.
- **Memory.** Jiro keeps episodes, facts and URL snapshots so a repeat question
  is cheap and a changed page is visible. Firecrawl is stateless per request.
- **Licensing.** MIT vs AGPL-3.0 matters if you embed the code in a product.
- **Ops.** Both can run in one container. Jiro's image has no browser by default;
  Firecrawl's crawling features lean on one.

## When to choose Jiro

- You need search, reading, citations and memory in one service.
- You want MIT terms and no per-request credits.
- You want an MCP server your agent can call without a session.
- You want to know when a page changed, not just fetch it once.

## When Firecrawl may fit

- Your problem is crawling a whole site with sitemap and depth controls.
- You would rather pay for a hosted API than run infrastructure.
- You need their extraction schema pipeline specifically.

## Honest limits

Jiro's crawler is deliberately basic: it follows links from a page and respects
robots.txt, but it is not a site-mapping crawler. For large-scale crawling,
Firecrawl (or Crawl4AI) is the better tool, and you can still point Jiro at the
resulting URLs.

## Cost

Firecrawl's hosted plans are usage-based; check their current pricing before
budgeting. Jiro is $0 plus the machine and any proxies you add. Neither number
includes the engineering time to run it.

See also: [vs Crawl4AI](crawl4ai.md) · [vs SerpAPI](serpapi.md) ·
[vs ScraperAPI](scraperapi.md)
