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
| **Streamable HTTP** | `jiro serve` -> `POST /mcp` | Remote agents |
| **HTTP+SSE (legacy)** | `GET /sse`, `POST /messages` | Older MCP clients |

## Protocol

The default revision is **`2026-07-28`**, which is stateless:

- No `initialize` / `initialized` handshake.
- No `Mcp-Session-Id`.
- Every request carries `MCP-Protocol-Version` and
  `params._meta.io.modelcontextprotocol/protocolVersion`, and they must agree.
- `Mcp-Method` must match the JSON-RPC method; `tools/call` also needs
  `Mcp-Name`.
- `GET /mcp/discover` returns capabilities, tools and extensions without a
  session.

Legacy `2025-11-25`, `2025-03-26` and `2024-11-05` clients still negotiate a
session over `initialize`. A client that sends neither a version nor `_meta` is
rejected rather than guessed at.

## Tools

26 tools. The ones most agents use first:

| Tool | Description |
|------|-------------|
| `search` | Web search across 9 engines, 6 search types |
| `get_context` | Search, read and return text sized to a token budget |
| `scrape` | URL -> markdown / text / html / json |
| `ai_search` | Agentic research with citations |
| `search_graph` | Query graph with a cited evidence packet |
| `web_query` | SQL-like structured query over the web |
| `social_scrape` | One of 12 social platforms, normalized |
| `research_thread` | Durable research: spawn, steer, pause, resume, collect |
| `dashboard` | MCP Apps panel for engine health, threads, cache and trust |

## Extensions

| Extension | What it adds |
|-----------|--------------|
| Tasks | Durable `task_submit` / `task_status` / `task_cancel` |
| Events | Progress notifications and watch events |
| Skills | Six guides over `skill://jiro/<name>`: research, social, stealth, freshness, citation, memory |
| Apps | `ui://jiro/dashboard.html`, rendered by an MCP Apps host; every button is a `tools/call` |

## Auth

MCP endpoints accept the same credentials as the REST API:
`X-API-Key: jsk_...` or `Authorization: Bearer <jwt>`, plus OAuth 2.1 for remote
clients. Tool calls enforce the same scopes as the HTTP routes, and dashboard
mutations hit the audit chain.

For the full reference, see [docs/mcp.md](docs/mcp.md).
