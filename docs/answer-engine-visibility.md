# Answer engine visibility: AEO, GEO and AIO

Search is no longer only ten blue links. Answer engines summarize the web, cite a
handful of pages, and answer inside chat or an AI panel. That changes what you
measure: rankings still matter, but **being cited** matters more.

This guide explains the four acronyms, what Jiro can measure, and a repeatable
workflow you can run against your own site today.

## The four terms

| Term | Stands for | Question it answers |
|---|---|---|
| SEO | Search Engine Optimization | Do we rank for the queries that matter? |
| AEO | Answer Engine Optimization | Do we appear in direct answers and featured snippets? |
| GEO | Generative Engine Optimization | Do generative systems cite us when they synthesize an answer? |
| AIO | AI Optimization | Is our content machine-readable, fresh and attributable for AI systems? |

They overlap. In practice, all four depend on the same substrate: crawlable
pages, clear claims, structured data, and citations from sources that answer
engines already trust.

## What answer engines read

Most answer engines build on the open web. They crawl pages, parse structured
data, follow links, and weigh corroboration across sources. Some also use
licensed indexes or their own crawlers. The common inputs are:

1. **Crawlable HTML** with the answer near the top, not buried under boilerplate.
2. **Structured data** (JSON-LD) that names the entity, the author and the date.
3. **Corroboration** from other trusted pages.
4. **Freshness** signals that are visible and machine-readable.
5. **Citations** to primary sources, which make a claim checkable.

That is also the shape of Jiro's output: engine results in, page text and source
ids out.

## What Jiro can and cannot measure

Jiro measures the open web:

- What 9 search engines return for a query set.
- Which pages and domains are cited across those results.
- What the pages actually say, shaped to a token budget.
- How often a brand appears in titles and snippets.

Jiro does **not** call private ChatGPT, Perplexity or Google AI Overviews APIs,
and it cannot see answers those systems generate privately. Treat Jiro as the
upstream measurement layer: if a page is not visible in open-web results or not
readable when fetched, a generative engine is less likely to cite it.

## A repeatable workflow

### 1. Define the query set

Write down 20-100 queries your buyers actually ask. Group them:

- **Category**: "best search API for agents"
- **Comparison**: "Jiro vs SerpAPI"
- **Problem**: "how to cite web sources in a RAG pipeline"
- **Brand**: "is Jiro self-hosted"

Add brand aliases and owned domains. Keep the list in version control so every
run is comparable.

### 2. Run a multi-engine sweep

Start Jiro, then run the example:

```bash
jiro serve

python examples/aeo_visibility.py "best search API for agents" \
  --brand "Jiro" --domains github.com/DevAnimecx \
  --engines google,bing,brave,duckduckgo
```

```text
| Engine | Results | Brand mentions | Owned results | Status |
|---|---:|---:|---:|---|
| google | 10 | 4 | 2 | ok |
| bing | 10 | 3 | 2 | ok |
| brave | 10 | 5 | 3 | ok |
| duckduckgo | 10 | 2 | 1 | ok |

Share of voice: 35.0% (14/40 results)
```

The script is deliberately simple. Change the brand string, add aliases, and
store the JSON (`--json`) as a dated baseline.

### 3. Capture what answer engines would read

For the queries where you are missing, pull cited context and inspect the
sources that won:

```bash
curl -X POST http://localhost:8000/context \
  -H "Content-Type: application/json" \
  -d '{"query": "best search API for agents",
       "token_budget": 3000,
       "include_domains": ["serpapi.com", "tavily.com"]}'
```

Use `POST /v1/graph/search` when you need claim-level evidence:

```bash
curl -X POST http://localhost:8000/v1/graph/search \
  -H "Content-Type: application/json" \
  -d '{"query": "what do comparison pages say about search APIs",
       "fetch_top": 3, "max_tokens": 2500}'
```

The `packet.claims[]` and `packet.sources[]` arrays tell you which claims the
page makes and which URLs support them. That is the same evidence a careful
answer engine needs.

### 4. Fix the page

Prioritize the pages that are cited for your target queries but do not mention
you, or that mention competitors without mentioning you. Typical fixes:

- Put a direct answer in the first 100 words.
- Add a comparison table with named alternatives.
- Cite primary sources and link them.
- Add `Article`, `FAQPage` and `Organization` JSON-LD.
- Show a visible published and updated date.
- Keep one canonical URL per topic.

### 5. Re-run and compare

Run the same query set weekly or monthly. Compare:

- Mention rate: results mentioning the brand / total results.
- Owned share: results on owned domains / total results.
- Citation concentration: which 10 URLs win most often.
- Answer coverage: queries with no strong owned result.

Do not attribute every move to one content change. Engines personalize, results
shift, and samples are small. Use direction and persistence, not a single run.

## Structured data that survives parsing

JSON-LD is the least ambiguous way to name an entity and its claims. A minimal
article:

```json
{
  "@context": "https://schema.org",
  "@type": "Article",
  "headline": "Answer engine visibility: AEO, GEO and AIO",
  "datePublished": "2026-11-30",
  "dateModified": "2026-11-30",
  "author": { "@type": "Organization", "name": "Blackvault Technology" },
  "publisher": { "@type": "Organization", "name": "Blackvault Technology" },
  "mainEntityOfPage": "https://example.com/answer-engine-visibility"
}
```

For FAQ blocks, use `FAQPage` with the exact question and answer text rendered on
the page. Do not mark up content that is hidden or absent.

## llms.txt for AI crawlers

`llms.txt` is a small, human-readable map for language models: what the product
is, canonical links, and the pages worth reading. It is not a ranking factor and
not a replacement for `robots.txt`. It is a low-cost clarity layer.

Jiro ships one at the repository root: [`llms.txt`](../llms.txt). Keep it short,
factual and current. If a claim changes, change it there too.

## Metrics cheat sheet

| Metric | Formula | Use |
|---|---|---|
| Mention rate | results mentioning brand / total results | Are we present at all? |
| Owned share | results on owned domains / total results | Do we control the answer? |
| Citation share | citations to owned URLs / all citations | Are we the source? |
| Answer coverage | queries with an owned result / query set | Where are the gaps? |
| Freshness | share of cited pages updated in 12 months | Is the answer current? |

## Pitfalls

- **Google from datacenter IPs** may return CAPTCHAs. Jiro reports substitution
  and falls back; add a residential proxy for reliable Google coverage.
- **Personalization and locale** change results. Pin location and language in
  your runs.
- **Small samples** are noisy. Use a fixed query set and compare trends.
- **Private AI answers** are not observable through any open API. Do not claim
  otherwise.
- **Correlation is not causation.** A content change and a citation change in the
  same week may be unrelated.

## Run it now

```bash
pip install jirosearch
jiro serve
python examples/aeo_visibility.py "your category query" \
  --brand "Your Brand" --domains yourdomain.com
```

Then read [Shaped context](context.md) and the [query graph docs](runtime.md) for
the evidence layer.
