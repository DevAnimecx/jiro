# Jiro vs Firecrawl

A practical note for teams choosing between a hosted scraping API and a
self-hosted search + agent service.

This page keeps only claims that are verifiable in Jiro's repository.
Firecrawl's features, deployment options, licensing and pricing change on
Firecrawl's schedule, so they are not asserted here. Verify current details in
the [Firecrawl documentation](https://docs.firecrawl.dev/).

## Jiro facts

| Fact | Where to verify |
|------|-----------------|
| MIT license | [LICENSE](../../LICENSE) |
| Self-hosted, one process; optional browser extra for JS pages | `Dockerfile`, `jiro/browser.py` |
| 9 search engines | `jiro/scraping/engine_catalog.py` |
| 12 social platforms | `jiro/scraping/social_catalog.py` |
| 29 MCP tools in the default profile | `jiro/ai/tools.py` (`mcp_tools()`) |
| Scrape a URL to markdown, text, HTML or JSON | `jiro/scraping/`, `POST /scrape` |
| Memory, watches and self-healing recipes | `jiro/memory/`, `jiro/watch/`, `jiro/heal/` |
| Cited research in one command | `jiro agent "..."`, `POST /ai/search` |
| Storage | One SQLite file on your infrastructure |

## What is genuinely different

- **Starting point.** Jiro starts from a question: it searches 9 engines, picks
  sources, reads them, extracts values and cites what it read. You can also point
  it directly at a URL.
- **Memory.** Jiro keeps episodes, facts and URL snapshots so a repeat question
  can reuse stored work and a changed page remains visible.
- **License.** Jiro is MIT licensed.
- **Ops.** Jiro runs as one process. Its default image has no browser; JS-heavy
  pages need the optional browser extra.

## When Jiro may fit

- You need search, reading, citations and memory in one service.
- You want MIT terms and no per-request credits.
- You want an MCP server your agent can call without a session.
- You want to know when a page changed, not just fetch it once.

## When a dedicated crawler may fit

- Your problem is crawling a whole site with sitemap and depth controls.
- You would rather pay for a hosted service than run infrastructure.
- You need a vendor's specific extraction pipeline.

Check Firecrawl's current capabilities and pricing in the
[Firecrawl documentation](https://docs.firecrawl.dev/) before deciding.

## Honest limits

Jiro fetches individual URLs (or batches of URLs); it does not crawl or map a
site. For large-scale crawling, use a dedicated crawler and point Jiro at the
resulting URLs.

See also: [vs Crawl4AI](crawl4ai.md) · [vs SerpAPI](serpapi.md) · [vs ScraperAPI](scraperapi.md)
