# Jiro MCP Server

> Model Context Protocol server for AI assistants.

This file is kept so links to the repository root do not 404. The maintained
guide is [docs/mcp.md](docs/mcp.md).

## Quick start

```bash
jiro connect            # detect installed clients and configure them
jiro connect cursor     # or name one
jiro connect --list     # 16 supported client ids
jiro connect codex --server http://box:8000 --api-key $JIRO_KEY
```

`jiro connect` writes the client's own config, backs up the previous file and
records the change for rollback.

## Transports

| Transport | Command / Endpoint | Use case |
|-----------|-------------------|----------|
| **stdio** | `jiro mcp` | Local agents (Claude Desktop, Cursor) |
| **Streamable HTTP** | `jiro mcp --transport http` → `POST /mcp` | Remote agents |
| **HTTP+SSE (legacy)** | `GET /sse`, `POST /messages` | Older MCP clients |

Protocol versions negotiated: `2025-03-26`, `2024-11-05`.

## Tools

25 tools. The ones most agents use first:

| Tool | Description |
|------|-------------|
| `search` | Web search across 9 engines, 6 search types |
| `get_context` | Search, read and return text sized to a token budget |
| `scrape` | URL → markdown / text / html / json |
| `ai_search` | Agentic research with citations |
| `search_graph` | Query graph with a cited evidence packet |
| `web_query` | SQL-like structured query over the web |
| `social_scrape` | One of 12 social platforms, normalized |
| `list_engines` | Engines with observed success rates |
| `research_thread` | Durable research: spawn, steer, pause, resume, collect |

## Auth

MCP HTTP endpoints accept the same credentials as the REST API:
`X-API-Key: jsk_...` or `Authorization: Bearer <jwt>`. Sessions are created on
`initialize` and identified by `Mcp-Session-Id`.

For the full reference, see [docs/mcp.md](docs/mcp.md).
