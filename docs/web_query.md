# Web-as-Database

Most search tools return links and leave the filtering to you. `web_query` lets
an agent ask for *facts* with a small, restricted SQL dialect:

```sql
SELECT facts, sources, confidence
FROM web
WHERE topic = 'Indian startup funding Q4 2026'
  AND freshness < 7d
  AND trust > 0.8
  AND domain NOT IN ('twitter.com', 'instagram.com')
ORDER BY relevance DESC
LIMIT 10
```

The response is structured:

```json
{
  "facts": [
    {
      "id": "f1",
      "text": "Indian startups raised $4.2 billion in Q4 2026.",
      "sources": ["https://techcrunch.com/..."],
      "source_ids": ["s1"],
      "confidence": 0.912,
      "trust": 0.9,
      "freshness_days": 3.66,
      "domain": "techcrunch.com",
      "url": "https://techcrunch.com/...",
      "title": "Indian startup funding hits $4.2B in Q4 2026"
    }
  ],
  "sources": [{"id": "s1", "url": "https://techcrunch.com/...", "trust": 0.9}],
  "confidence": 0.865,
  "plan": {"calls": [{"query": "...", "engine": "auto"}], "time_range": "week"},
  "diagnostics": {"results": 30, "after_filters": 6, "excluded": {"freshness": 4}},
  "gaps": []
}
```

## Grammar

```
SELECT <projection>[, ...]
FROM web
[WHERE topic = '<question>'
   [AND freshness <op> <duration>]
   [AND trust <op> <0..1>]
   [AND domain [NOT] IN ('a.com', 'b.com')]
   [AND engine = <name>]]
[ORDER BY relevance|freshness|trust|confidence [ASC|DESC]]
[LIMIT 1..100]
```

- `SELECT *` returns every available field.
- `freshness` accepts `s`, `m`, `h`, `d`, `w`, `mo`, `y` and the spaced form
  (`2 weeks`).
- `trust` is the Beta posterior from the trust graph (T9, built on T4). Unknown
  domains are scored at the prior (0.5 by default); a manual override wins over
  the posterior. See [Trust Graph](trust.md).
- Conditions combine with `AND` only. `OR` is rejected with a hint; run two
  queries and merge the facts instead.
- The topic is a quoted string. Quotes inside a string are escaped by doubling
  (`'Robert''s funding'`), as in SQL.
- Only one statement is allowed. `;` is accepted at the end.

Anything outside the grammar is rejected with a character position and a hint,
never a stack trace.

## CLI

```bash
jiro query run "SELECT facts FROM web WHERE topic = 'rust 2026' AND freshness < 7d LIMIT 5"
jiro query parse "SELECT facts FROM web WHERE topic = 'a' LIMIT 5"
jiro query example
```

Add `--json` to `run` or `parse` for machine-readable output.

## MCP

`web_query` is a single MCP tool:

```json
{"name": "web_query", "arguments": {"sql": "SELECT facts FROM web WHERE topic = 'a' LIMIT 5"}}
```

The tool returns `{facts, sources, confidence}` inside the JSON body, plus a
short summary line. Agents do not need a search → scrape → extract loop.

## How it executes

1. `parse` validates the text into a `WebQuerySpec`.
2. `planner` turns it into search calls. `freshness` is pushed down as the
   engine `time_range`; domains are pushed down as engine filters.
3. `executor` runs the searches in parallel, merges duplicate URLs, filters by
   domain, date and trust, and fetches the top pages for claim extraction.
4. The existing packet builder extracts sentence-level claims. Each claim
   keeps the URL that supports it.
5. Facts are scored and ordered. The result includes the plan, filter counts
   and gaps so an agent can see *why* something was excluded.

## Configuration

```yaml
web_query:
  enabled: true
  default_limit: 10
  max_limit: 50
  fetch_top: 3
  max_tokens: 1200
  parallel_engines: 3
```

Disable the surface with `web_query.enabled: false`. The MCP tool then returns
a clear "disabled" error instead of failing silently.

## Design notes

- **No new datastore.** The executor reads the existing trust graph in SQLite
  and, unless `record_trust` is false, feeds the query's evidence back into it.
- **No new scraper.** Page fetches reuse `jiro.extract.scrape_url`.
- **No LLM requirement.** Claim extraction is deterministic; the LLM stays
  optional for other surfaces.
- **Bounded.** `LIMIT` is capped, `fetch_top` is capped, and the packet has a
  token budget.
