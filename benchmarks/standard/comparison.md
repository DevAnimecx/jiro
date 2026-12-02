# Jiro v0.6.1 vs. Crawl4AI vs. Firecrawl on the same 100 queries

This file exists so the comparison is reproducible, not so it can be quoted out
of context. **Only the Jiro column has been measured by this repository.** The
other two columns are the commands to produce a number, not a number.

## What is actually being compared

| | Jiro 0.6.1 | Crawl4AI | Firecrawl |
|---|:---:|:---:|:---:|
| Search across engines | Yes (9 engines, fallback) | No (crawl only) | Yes |
| Self-hosted | Yes | Yes | No (hosted API) |
| Storage | SQLite file | Your choice | Their cloud |
| Memory of past runs | Yes (episodic + semantic) | No | No |
| Watches / monitoring | Yes | No | No |
| Self-healing scrapers | Yes | No | No |
| MCP server | Yes (26 tools, 2026-07-28) | No | Partial |
| Agent CLI | `jiro agent "..."` | Python API | API/SDK |
| License | MIT | Apache-2.0 | AGPL-3.0 (self-host) |
| Cost per query | Your infrastructure | Your infrastructure | Per credit |

The products are not interchangeable. Crawl4AI fetches a URL you already have.
Firecrawl fetches and extracts at a hosted endpoint. Jiro searches, fetches,
remembers, and answers. A latency comparison across them measures different
work.

## Run the same queries

Jiro:

```bash
jiro serve &
jiro bench --out benchmarks/standard/jiro.json
```

Crawl4AI (fetch-only baseline — no search, so the URLs come from a search
engine you supply):

```python
# pip install crawl4ai
import asyncio, json
from crawl4ai import AsyncWebCrawler

URLS = json.load(open("benchmarks/standard/urls.json"))  # produced by your search step

async def main():
    async with AsyncWebCrawler() as crawler:
        for url in URLS:
            result = await crawler.arun(url)
            print(url, len(result.markdown or ""))

asyncio.run(main())
```

Firecrawl:

```bash
# requires FIRECRAWL_API_KEY; this is a paid hosted service
curl -s -X POST https://api.firecrawl.dev/v1/scrape \
  -H "Authorization: Bearer $FIRECRAWL_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"url":"https://example.com","formats":["markdown"]}'
```

## Reporting rules used here

1. Publish the raw JSON report, not a summary table.
2. Say which engine set, concurrency and date produced it.
3. Never mix a fresh pass and a cached pass in the same percentile.
4. Mark synthetic runs as synthetic.
5. If a competitor was not run, write "not measured", not an estimate.

## Why there is no filled-in competitor row

Running Firecrawl needs a paid API key and Crawl4AI is not a dependency of this
repository. Shipping invented numbers would be worse than shipping none. If you
run them on this query set, open a PR with the JSON and the date; it will be
added with attribution.
