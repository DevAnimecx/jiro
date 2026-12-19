# API reference

Jiro is a plain HTTP/JSON service. Everything the CLI and the MCP server do goes
through these routes, so anything an agent can do you can do with `curl`.

- Interactive schema: `GET /docs` (Swagger UI) and `GET /openapi.json`.
- Base URL: `http://127.0.0.1:8000` by default.
- Content type: `application/json` unless noted.
- Auth: `X-API-Key: jsk_...` or `Authorization: Bearer <jwt>` when enabled.

## Route groups

| Group | Routes | Purpose |
|-------|-------:|---------|
| `/search`, `/search.json` | 5 | Multi-engine search, JSON/CSV/XML/RSS |
| `/ask`, `/verify` | 2 | Verified answers with receipts; claim/packet verification |
| `/receipts/*` | 4 | Evidence packets, re-verify, per-packet bundle |
| `/provenance/*` | 5 | Ledger summary/list/verify, JSONL/A12 export, audit pack |
| `/collections/*` | 6 | Private collections: roots, documents, FTS5/BM25 search |
| `/scrape` | 2 | Read a URL as markdown/text/HTML, recipes |
| `/context` | 1 | Search + read + fit a token budget |
| `/v1/graph/*` | 13 | Query graph, plan, evidence packets, handoff |
| `/ai/*` | 5 | AI research, classify, summarize |
| `/social/*` | 5 | 12 platforms, normalized posts |
| `/memory/*` | 11 | Episodes, facts, timeline, diff, trust, dream, forget |
| `/threads/*` | 7 | Durable research threads |
| `/trust/*` | 4 | Graph, report, overrides |
| `/tasks/*` | 5 | Durable task runtime |
| `/mcp/*` | 6 | Stateless MCP transport, discover, skills |
| `/oauth/*`, `/.well-known/*` | 6 | OAuth 2.1, resource metadata |
| `/health`, `/engines`, `/metrics` | 6 | Health, engine state, Prometheus |
| `/analytics/*` | 11 | Usage, AEO/GEO visibility |
| `/compliance/*`, `/audit/*` | 5 | Audit chain, retention, export |
| `/plugins/*` | 7 | Engine plugins |
| `/jobs/*`, `/alerts/*`, `/proxy/*` | 7 | Jobs, alerts, proxy status |

132 paths in total. The OpenAPI document is the source of truth; this page is
the map. The offline Workbench (`/workbench`, `/workbench/static/app.css`,
`/workbench/static/app.js`) is served by the same app and excluded from the
OpenAPI schema.

## Receipts and provenance

```bash
curl -X POST http://localhost:8000/ask \
  -H "Content-Type: application/json" \
  -d '{"query": "When was Python first released?", "scope": "web"}'

curl -X POST http://localhost:8000/verify \
  -H "Content-Type: application/json" \
  -d '{"claim": "Python was created by Guido van Rossum.", "scope": "web"}'
```

- `POST /ask`: `query`, optional `scope` (`web | collection | both`),
  `collection_ids`, `max_sources`. Returns a `jiro.receipts/v1` packet.
- `POST /verify`: `claim`, or `packet_id` with optional `claim_id`.
- `GET /receipts`, `GET /receipts/{packet_id}`,
  `POST /receipts/{packet_id}/verify`, `GET /receipts/{packet_id}/bundle`.
- `GET /provenance/summary`, `/provenance/ledger`, `/provenance/verify`,
  `/provenance/export?format=jsonl|a12`, `/provenance/audit-pack`.

## Collections

- `GET /collections/roots`: operator-registered roots and `root://` aliases.
- `GET/POST /collections`: list and create.
- `GET/POST /collections/{id}/documents`: list documents, or ingest
  `{ "path": "root://notes/doc.md" }`, `{ "text": "...", "title": "..." }` or
  `{ "url": "https://..." }`.
- `GET/DELETE /collections/{id}/documents/{document_id}`.
- `POST /collections/search`: `{ "query": "...", "collection_ids": [], "limit": 10 }`;
  results are BM25-ranked chunks labeled `private`.

See [receipts.md](receipts.md) for schema details, statuses, refusal reasons and
the Workbench.

## Search

```bash
curl "http://127.0.0.1:8000/search.json?q=python+asyncio&engine=auto&num=5"
```

| Parameter | Default | Notes |
|-----------|---------|-------|
| `q` | required | Query |
| `engine` | `google` | Any of the 9 engines, or `auto` |
| `num` | `10` | Results requested; pagination tops up short pages |
| `type` | `web` | `web`, `images`, `news`, `videos` |
| `fresh` | `false` | Bypass the cache |
| `start` | `0` | Page offset |
| `location`, `language` | `us`, `en` | Engine hints |
| `time_range` | `any` | `hour`, `day`, `week`, `month`, `year` |
| `include_domains`, `exclude_domains` | none | Comma-separated |
| `start_date`, `end_date` | none | ISO dates |
| `format` | `json` | `json`, `csv`, `xml`, `rss` |

Response:

```json
{
  "search_metadata": {
    "engine": "bing",
    "engine_requested": "google",
    "engine_substituted": true,
    "cached": false,
    "total_time_taken": 0.81,
    "skipped_engines": [{"engine": "google", "error_code": "engine_blocked"}]
  },
  "search_information": {"organic_results_count": 5},
  "organic_results": [
    {"position": 1, "title": "...", "link": "https://...", "snippet": "..."}
  ]
}
```

Read `engine_substituted` before trusting `engine`. Jiro never silently pretends
a fallback was the engine you asked for.

## Scrape

```bash
curl -X POST http://127.0.0.1:8000/scrape \
  -H "Content-Type: application/json" \
  -d '{"url": "https://example.com", "format": "markdown", "stealth": false}'
```

`format` is `markdown`, `text` or `html`. Add `recipe` for structured fields:

```json
{"url": "https://example.com", "recipe": {"css": {"title": "h1"}}}
```

Private addresses are rejected unless the server is configured to allow them.

## Context

```bash
curl -X POST http://127.0.0.1:8000/context \
  -H "Content-Type: application/json" \
  -d '{"query": "EU AI Act deployer duties", "token_budget": 2500,
       "fresh_days": 90, "include_domains": ["europa.eu"]}'
```

Returns `context`, `sources[]` (with token counts and `fetched`) and
`budget {requested, used, remaining}`. `fetch_pages: false` uses snippets only.

## Graph search

```bash
curl -X POST http://127.0.0.1:8000/v1/graph/search \
  -H "Content-Type: application/json" \
  -d '{"query": "compare vector databases", "fetch_top": 3, "max_tokens": 2000}'
```

Every claim carries `source_ids` that resolve in `packet.sources[]`. Unresolved
claims are flagged, not dropped. `POST /v1/graph/plan` validates a graph without
network access.

## Memory

```bash
curl "http://127.0.0.1:8000/memory/search?q=vector+databases&limit=5"
curl "http://127.0.0.1:8000/memory/timeline?url=https://example.com"
curl -X POST http://127.0.0.1:8000/memory/forget \
  -H "Content-Type: application/json" -d '{"confirm": true}'
```

Identity comes from the authenticated key, never from a request parameter.

## Threads

```bash
curl -X POST http://127.0.0.1:8000/threads \
  -H "Content-Type: application/json" \
  -d '{"question": "How do vector databases compare?", "max_nodes": 5}'
curl http://127.0.0.1:8000/threads/<id>
curl -X POST http://127.0.0.1:8000/threads/<id>/steer \
  -H "Content-Type: application/json" -d '{"instruction": "narrow to open source"}'
```

## MCP

`POST /mcp` speaks the stateless `2026-07-28` revision: no handshake, no
`Mcp-Session-Id`, per-request `_meta`. `GET /mcp/discover` returns capabilities,
tools and extensions without a session. See [mcp.md](mcp.md).

## Errors

| Status | Meaning |
|--------|---------|
| 400 | Invalid parameter or query grammar |
| 401 | Missing/invalid key |
| 403 | Key lacks the scope |
| 404 | Unknown route, thread or task |
| 409 | Lease or state conflict |
| 422 | Schema validation failed |
| 429 | Rate limit or upstream engine limit |
| 502 | Every engine failed; body lists attempts |

```json
{
  "detail": {
    "error": "all engines failed for this query",
    "attempted": ["google", "bing"],
    "errors": [{"engine": "google", "error_code": "engine_blocked"}]
  }
}
```

## Rate limits and usage

`GET /usage` returns counters for the current key. Limits are configured under
`auth.rate_limit` and are off by default. `GET /metrics` exposes Prometheus
counters for requests, latency and engine outcomes.

## Pagination

Search uses `start` + `num`. List endpoints use `limit` + `offset` and return
`total` when cheap to compute. MCP list results carry `ttlMs` and `cacheScope`.
