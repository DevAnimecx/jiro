# Jiro vs Crawl4AI

A practical note for teams choosing between a crawler library and a self-hosted
search + agent service.

This page keeps only claims that are verifiable in Jiro's repository.
Crawl4AI's features, integrations and license terms change on its schedule, so
they are not asserted here. Verify current details in the
[Crawl4AI documentation](https://docs.crawl4ai.com/).

## Jiro facts

| Fact | Where to verify |
|------|-----------------|
| MIT license | [LICENSE](../../LICENSE) |
| Form factor: HTTP service, CLI and MCP server | `jiro/server/`, `jiro/cli*.py`, `jiro/mcp/` |
| 9 search engines | `jiro/scraping/engine_catalog.py` |
| 12 social platforms | `jiro/scraping/social_catalog.py` |
| Scrape a URL to markdown, text, HTML or JSON | `jiro/scraping/`, `POST /scrape` |
| 29 MCP tools, stateless `2026-07-28` default | `jiro/ai/tools.py`, `jiro/mcp/` |
| Memory, watches and self-healing recipes | `jiro/memory/`, `jiro/watch/`, `jiro/heal/` |
| Cited research in one command | `jiro agent "..."` |

## What is genuinely different

- **Starting point.** Jiro starts from a question and finds URLs itself. You can
  also give it URLs directly.
- **Surface.** Jiro runs as a service with a REST API, an MCP server and a CLI,
  so an agent can call it without embedding Python.
- **State.** Jiro remembers what it read and can report what changed. You can
  inspect the SQLite file it uses.
- **Scope.** Jiro fetches individual URLs; it is not a site crawler. If you need
  link-following traversal, sitemap handling or depth controls, pair a dedicated
  crawler with Jiro.

## When Jiro may fit

- You need search + fetch + citations + memory behind one API.
- You want an MCP server your agent can call directly.
- You want to know when a page changed.
- You want MIT terms.

## When a crawler library may fit

- Your problem is crawling a large site with precise depth and sitemap rules.
- You are building a Python pipeline and a library is simpler than a service.
- You need a specialized extraction or browser-automation API.

Check Crawl4AI's current features and license in the
[Crawl4AI documentation](https://docs.crawl4ai.com/) before deciding.

## Honest limits

Jiro is not a replacement for a full crawler. It fetches the URLs you pass it
and does not follow links or map a site. The two compose: crawl with your
crawler of choice, then point Jiro at the URLs for citations and watches.

## Cost

Jiro costs $0 in license fees. The real cost is the machine, any proxies and the
engineering work to run and monitor it.

See also: [vs Firecrawl](firecrawl.md) · [vs SerpAPI](serpapi.md) · [vs ScraperAPI](scraperapi.md)
