# Shaped context

`POST /context` answers one question: **"give me the web about X, sized for my
model."** It searches, optionally reads the top pages, filters by domain and
date, and returns a single cited block that fits a token budget.

Without it, an agent chains `search` and `scrape`, then guesses how much text
to keep. That is three failure points and two ways to blow the context window.
Here it is one call with one number.

## Request

```bash
curl -X POST http://localhost:8000/context \
  -H "Content-Type: application/json" \
  -d '{
    "query": "EU AI Act obligations for deployers",
    "token_budget": 2500,
    "max_sources": 6,
    "fresh_days": 90,
    "engine": "auto",
    "fetch_pages": true,
    "max_fetch": 4,
    "include_domains": ["europa.eu", "europarl.europa.eu"],
    "exclude_domains": ["medium.com"]
  }'
```

| Field | Default | Meaning |
|-------|---------|---------|
| `query` | required | Search query or question |
| `token_budget` | 4000 | Hard ceiling for the `context` string |
| `max_sources` | 8 | Maximum numbered sources |
| `engine` | `auto` | `auto` or any configured engine |
| `type` | `web` | `web`, `news`, `images`, `videos` |
| `fetch_pages` | `true` | Read result pages instead of using snippets |
| `max_fetch` | 5 | How many pages to read |
| `fresh_days` | none | Keep only results dated inside this window |
| `include_domains` | none | Keep only these domains |
| `exclude_domains` | none | Drop these domains |
| `start_date` / `end_date` | none | Explicit `YYYY-MM-DD` window |

## Response

```json
{
  "query": "EU AI Act obligations for deployers",
  "context": "[1] ...\nhttps://...\nPublished: 2026-08-12\n\nDeployers must ...\n\n---\n\n[2] ...",
  "sources": [
    {
      "position": 1,
      "title": "...",
      "url": "https://...",
      "date": "2026-08-12",
      "tokens": 612,
      "truncated": true,
      "fetched": true,
      "fetch_error": null
    }
  ],
  "budget": {
    "requested": 2500,
    "used": 2331,
    "remaining": 169,
    "tokenizer": "tiktoken:o200k_base"
  },
  "filters": {
    "fresh_days": 90,
    "start_date": "2026-09-01",
    "end_date": null,
    "include_domains": ["europa.eu"],
    "exclude_domains": []
  },
  "search": {
    "engine": "bing",
    "engine_requested": "auto",
    "status": "success",
    "cached": false,
    "results": 14,
    "matched_filters": 6,
    "undated": 2
  },
  "warnings": [],
  "latency_ms": 2841.7
}
```

`context` is what you paste into a prompt. `sources` is what you cite. The two
are generated together, so a source id in the text always resolves.

## How the budget is spent

Each source gets an equal share of what remains, after its header is paid for.
A short page does not release its unused share to later pages — the leftover is
reported as `budget.remaining` rather than filled with padding. Excerpts are
chosen by query-term overlap first, then cut on paragraph boundaries. If a
single paragraph exceeds the budget it is cut at a character boundary and ends
with `…`.

Budgeting is approximate. `tokenizer` says which counter was used:
`tiktoken:o200k_base` when the BPE file is available, `estimator:chars/4`
otherwise. Treat `used` as a planning bound, not a billing measure.

## Freshness is honest about missing dates

Search APIs do not always return dates. Applying a window naively would drop
every undated page, which is most of them on some engines. Instead:

1. `fresh_days` sets the engine's coarse `time_range` (`day`, `week`, `month`,
   `year`) as a pre-filter.
2. The exact day window is applied after the response.
3. Dated results outside the window are dropped.
4. Undated results are kept, counted in `search.undated`, and mentioned in
   `warnings` when something was dropped.

If a caller needs dated results only, it can filter on `sources[].date`.

## Page reads

`fetch_pages: true` reads up to `max_fetch` result pages through the same
scraper as `POST /scrape`, including the SSRF guard and robots.txt gate.
`fetch_pages: false` makes no request to the result pages and is much faster.

A failed read is not a failed request: the source falls back to its search
snippet and records `fetch_error` (`timeout`, `EngineBlockedError`,
`ScrapeError`, ...). Fetches run four at a time.

## MCP

The `get_context` tool takes the same arguments and returns the block as text,
so an agent can call it without a second request:

```
get_context(query="EU AI Act obligations for deployers",
            token_budget=2500,
            fresh_days=90,
            include_domains=["europa.eu"])
```
