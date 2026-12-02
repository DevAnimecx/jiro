# Jiro vs Crawl4AI

A practical comparison for teams choosing between a **crawler library** and a
**self-hosted search + agent service**.

## Feature comparison

| Feature | **Jiro (MIT, self-hosted)** | **Crawl4AI** |
|---------|-----------------------------|--------------|
| Form factor | HTTP service + CLI + MCP server | Python library (plus a Docker server) |
| Web search across engines | Yes, 9 engines | No; you supply URLs |
| Scrape a URL to markdown | Yes | Yes, the core feature |
| Crawl a site | Basic (follow links, robots.txt) | Yes, with depth and sitemap controls |
| Structured extraction | Recipes (CSS/XPath), JSON-LD | Yes, CSS/XPath/LLM extraction |
| Memory of past runs | Yes: episodes, facts, snapshots | No |
| Watches / change diffs | Yes | No |
| Self-healing scrapers | Yes | No |
| Cited research in one command | `jiro agent "..."` | No |
| MCP server | 26 tools, 2026-07-28 | No (library) |
| License | MIT | Apache-2.0 |
| Cost | $0 + your infrastructure | $0 + your infrastructure |

## What is genuinely different

- **Starting point.** Crawl4AI starts from a URL. Jiro starts from a question and
  finds the URLs itself. If your pipeline already knows the URLs, Crawl4AI's
  crawler and extraction API are deeper.
- **Surface.** Crawl4AI is a library you import. Jiro is a long-running service
  with a REST API, an MCP server and a CLI, so an agent can call it without
  embedding Python.
- **State.** Jiro remembers what it read and can tell you what changed. Crawl4AI
  returns a result per call.
- **Crawling depth.** Crawl4AI wins on site-scale crawling, sitemaps, deep
  traversal and browser control. Jiro's crawler is intentionally basic.

## When to choose Jiro

- You need search + fetch + citations + memory behind one API.
- You want an MCP server your agent can call directly.
- You want to know when a page changed.
- You want MIT terms.

## When Crawl4AI may fit

- Your problem is crawling a large site with precise depth and sitemap rules.
- You are building a Python pipeline and a library is simpler than a service.
- You need its specific extraction and browser automation features.

## Honest limits

Jiro is not a replacement for a full crawler. It follows links from a page and
respects robots.txt; it does not map a site. The two compose well: crawl with
Crawl4AI, then point Jiro at the URLs for citations, memory and watches.

## Cost

Both are $0 in license terms. The real cost is the machine, any proxies, and the
engineering time to run and monitor it. Jiro's default image has no browser;
Crawl4AI's crawling leans on one.

See also: [vs Firecrawl](firecrawl.md) · [vs SerpAPI](serpapi.md) ·
[vs ScraperAPI](scraperapi.md)
