# MCP Integration — Jiro as a Model Context Protocol Server

**Jiro** ships a full **Model Context Protocol (MCP)** server so AI agents
(Claude Desktop, Cursor, Continue.dev, Zed, Cline, VS Code) can call live web
search, page scraping and agentic research directly.

## Transports

| Transport | Command / Endpoint | Use case |
|-----------|-------------------|----------|
| **stdio** | `jiro mcp` | Local agents (Claude Desktop, Cursor) |
| **Stateless HTTP** | `POST /mcp` | Remote agents on MCP 2026-07-28 |
| **Streamable HTTP (legacy)** | `POST /mcp` + `GET /mcp` + `DELETE /mcp` | Clients on 2025-11-25 and older |
| **HTTP+SSE (legacy)** | `GET /sse`, `POST /messages` | Older MCP clients |

Default protocol: `2026-07-28` (stateless, no handshake, no `Mcp-Session-Id`).
Legacy `initialize` sessions are still negotiated for `2025-11-25`,
`2025-03-26` and `2024-11-05`.

## Stateless requests (2026-07-28)

Every request is self-contained. There is no `initialize` call and no session
to create, resume or delete.

```http
POST /mcp
MCP-Protocol-Version: 2026-07-28
Mcp-Method: tools/list
Content-Type: application/json

{"jsonrpc":"2.0","id":1,"method":"tools/list",
 "params":{"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28"}}}
```

- `MCP-Protocol-Version` and `params._meta.io.modelcontextprotocol/protocolVersion`
  must both be present and agree.
- `Mcp-Method` must match the JSON-RPC method. `tools/call` also requires
  `Mcp-Name` matching the tool name.
- `server/discover` returns capabilities, supported versions and extensions.
  It does not embed the tool catalog.
- List results carry `ttlMs` and `cacheScope`; every result carries
  `resultType: "complete"`.
- `GET /mcp` and `DELETE /mcp` return `405` on the stateless path.

## Extensions

The server advertises four extensions in `server/discover`. A client opts in
per request through
`params._meta.io.modelcontextprotocol/clientCapabilities.extensions`; if that
map is present and omits an extension, its methods return `-32601`. A request
with no capability map (legacy stdio clients) is treated as unspecified.

| Extension | Methods | Notes |
|-----------|---------|-------|
| `io.modelcontextprotocol/tasks` | `tasks/get`, `tasks/update`, `tasks/cancel` | Backed by the durable task runtime. `tasks/update` accepts MRTR `inputResponses`. |
| `io.modelcontextprotocol/events` | `events/list`, `events/poll`, `events/stream`, `events/subscribe` | Task lifecycle and watch events. Stateless: subscribe returns a cursor and poll descriptor. `events/stream` is a bounded long-poll. |
| `io.modelcontextprotocol/skills` | `skills/list`, `skills/get` | Six `SKILL.md` documents with YAML frontmatter and `sha256:<hex>` manifests, readable at `skill://jiro/<name>`. |
| `io.modelcontextprotocol/ui` | resources only | Apps are HTML resources under `ui://`, served as `text/html;profile=mcp-app`. |

Skills and apps also appear in `resources/list`; `resources/read` serves their
content.

### Skills

Jiro ships six skills that teach a client how to use the server well:

| Skill | Advice |
|-------|--------|
| `research` | Fan a research question into five sub-queries and use `ai_search`/`search_graph`, not one bare search. |
| `social` | Run `social_search` on Reddit, X and LinkedIn in parallel, then deduplicate authors. |
| `stealth` | After a 403 or bot wall, retry once with stealth scraping, then stop. |
| `freshness` | Use `time_range=day`/`week` and cite publish dates. |
| `citation` | Cite every claim with a `source_id` or URL from the evidence packet. |
| `memory` | Check `memory_search` first when the memory capability is advertised. |

Every skill is a `SKILL.md` with YAML frontmatter (`name`, `description`,
`version`) and a markdown body. The SHA-256 digest covers the whole document,
so editing a skill changes its manifest and clients re-pull it.

Read them without an MCP session:

```bash
curl http://localhost:8000/mcp/skills             # list + digests
curl http://localhost:8000/mcp/skills/manifest    # digests only
curl http://localhost:8000/mcp/skills/research    # JSON with content
curl http://localhost:8000/mcp/skills/research/SKILL.md
```

The same documents are available over JSON-RPC via `skills/list`,
`skills/get`, and `resources/read` on `skill://jiro/<name>`.

## Authorization

Remote MCP authorization follows the 2026-07-28 profile. When `auth.enabled`
is true, unauthenticated `/mcp` requests return `401` with a
`WWW-Authenticate` header pointing at the protected resource metadata.

| Endpoint | Purpose |
|----------|---------|
| `GET /.well-known/oauth-protected-resource` | RFC 9728 resource metadata |
| `GET /.well-known/oauth-protected-resource/mcp` | Same, path-scoped form |
| `GET /.well-known/oauth-authorization-server` | RFC 8414 metadata |
| `GET /.well-known/openid-configuration` | OIDC discovery alias |
| `POST /oauth/register` | DCR fallback (deprecated, public clients only) |
| `GET /oauth/authorize` | Authorization code + PKCE S256 |
| `POST /oauth/token` | Code exchange and ID-JAG exchange |

Client registration is tried in this order:

1. **Pre-registered** clients from `auth.oauth.clients` in config.
2. **CIMD** (recommended): `client_id` is an HTTPS URL with a path. Jiro
   fetches the JSON document, requires `client_id` to match exactly, and
   validates every redirect URI. Fetches are SSRF-checked, capped at 64 KiB
   and cached for five minutes.
3. **DCR** (fallback): `POST /oauth/register` returns a `jrc_` client id.

The authorize step authenticates with the same credential as the REST API
(`X-API-Key` or `Authorization: Bearer`), requires PKCE `S256`, and returns
the code with `iss` (RFC 9207). Tokens are Jiro JWTs whose `aud` is bound to
`<base>/mcp`.

A browser that reaches `/oauth/authorize` without a credential gets a small
built-in consent page instead of a bare error: the user pastes an API key,
Jiro mints the code, and redirects back to the client's registered
`redirect_uri`. No HTML assets or external login service are involved.

**Enterprise-Managed Authorization (EMA).** When at least one
`auth.oidc.<provider>` is configured, the server advertises
`io.modelcontextprotocol/enterprise-managed-authorization`, adds
`urn:ietf:params:oauth:grant-profile:id-jag` to the authorization server
metadata, and accepts `urn:ietf:params:oauth:grant-type:jwt-bearer` at
`/oauth/token`. The ID-JAG is validated against the IdP's JWKS with the
issuer and audience checked; its `resource` claim must be this server.

## Setup

```bash
jiro connect            # detect installed clients and configure them
jiro connect cursor     # or name one
jiro connect --list     # 16 supported ids
jiro connect codex --server http://box:8000 --api-key $JIRO_KEY
```

The command writes the client's own config file, backs up the previous one, and
records the change for rollback. To undo: `jiro setup --uninstall --client cursor`.

## Tools

29 tools, with an optional `minimal` profile. The core ones:

| Tool | Description |
|------|-------------|
| `search` | Web search across 9 engines, 6 search types (web/images/news/videos/shopping/places) |
| `get_context` | Search, read and return one context block sized to a token budget |
| `scrape` | URL → markdown / text / html / json |
| `ask` | Verified answer with an evidence packet and claim-level receipts |
| `verify` | Verify a claim, a stored packet, or an audit pack |
| `collections` | Create, ingest, list and search private local collections (SQLite FTS5/BM25) |
| `ai_search` | Agentic research with citations (plan → search → read → synthesize) |
| `search_graph` | Execute a query graph, return the evidence packet |
| `web_query` | SQL-like structured query over the web with freshness, trust and domain filters |
| `social_scrape` | One of 12 social platforms, normalized output |
| `list_engines` | Engines with their observed success rate |
| `research_thread` | Durable research: spawn, steer, pause, resume, collect |

### Tool profiles

```bash
jiro mcp --profile minimal       # stdio server
jiro connect --profile minimal   # write the flag into client configs
```

- `full` (default): all 29 tools.
- `minimal`: only `search`, `get_context`, `scrape`, `ask`, `verify`,
  `collections`. `tools/list` returns just those six; calling any other tool
  returns JSON-RPC `-32602` (`INVALID_PARAMS`) with the available tools in
  `error.data.available_tools`. `JIRO_MCP_PROFILE=minimal` works as an env
  alternative.

## Prompts

- `search_and_summarize` — search the web and produce a cited summary.
- `compare_engines` — compare results across google/bing/brave.

## Autocompletion

The server provides argument completion for engine names, search types, time
ranges and scrape formats.

## Claude Desktop (manual)

`jiro connect claude` writes this for you. If you prefer to edit it yourself:

```json
{
  "mcpServers": {
    "jiro": {
      "command": "jiro",
      "args": ["mcp"],
      "env": { "JIRO_CONFIG": "~/.jiro/config.yaml" }
    }
  }
}
```

## Cursor / Continue.dev / Zed / Cline

Run `jiro connect <id>`; it knows each client's config path and schema. For
remote access use `jiro mcp --transport http` and connect to
`http://host:8000/mcp` with your `X-API-Key` or `Authorization: Bearer <jwt>`.

## Auth

MCP HTTP endpoints accept the same credentials as the REST API:
`X-API-Key: jsk_...` or `Authorization: Bearer <jwt>`. Sessions are created on
`initialize` and identified by `Mcp-Session-Id`; they support resume via
`Last-Event-ID` and per-key rate limits.
