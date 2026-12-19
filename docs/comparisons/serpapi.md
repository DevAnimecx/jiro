# Jiro vs SerpAPI

A practical note for developers choosing a **search API**.

This page keeps only claims that are verifiable in Jiro's repository. SerpAPI's
features, MCP support, licensing and pricing change on SerpAPI's schedule, so
they are not asserted here. Verify current details at
[serpapi.com](https://serpapi.com/).

## Jiro facts

| Fact | Where to verify |
|------|-----------------|
| MIT license | [LICENSE](../../LICENSE) |
| Self-hosted, no Jiro account or per-query fee | Run `jiro serve` from this repository |
| 9 search engines | `jiro/scraping/engine_catalog.py` (`BUILTIN_ENGINE_NAMES`) |
| 12 social platforms | `jiro/scraping/social_catalog.py` (`SOCIAL_PLATFORMS`) |
| 29 MCP tools in the default profile (6 in `minimal`) | `jiro/ai/tools.py` (`mcp_tools()`, `MCP_MINIMAL_TOOLS`) |
| Cited evidence packets and verified answers | `jiro/receipts/`, `POST /ask`, `jiro ask --verified` |
| Query graphs with gap reporting | `jiro/graph/`, `POST /v1/graph/search` |

## When Jiro may fit

- You want to run search, page reading and agent tools on your own infrastructure.
- You need MCP tools for clients such as Claude Desktop, Cursor, VS Code or Codex.
- You want no per-query billing and MIT terms.
- You need cited evidence packets and local state in SQLite.

## When a hosted search API may fit

- You prefer a managed service and do not want to operate infrastructure.
- You need a vendor SLA or support contract.
- Your volume is predictable enough for the vendor's current pricing to be simple.

Check SerpAPI's current plans, features and terms directly at
[serpapi.com](https://serpapi.com/) before deciding.

See also: [vs Tavily](tavily.md) · [vs ScraperAPI](scraperapi.md) · [vs Bright Data](bright-data.md)
