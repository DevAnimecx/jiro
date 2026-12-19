# Web Search API Market — Ranked Comparison

> **Historical internal snapshot (2026-10-22, Jiro 0.4.0 era).** Superseded by Jiro 0.6.3
> (9 search engines, 12 social platforms, 29 MCP tools, MIT). The vendor figures below were
> fetched on that date and are not maintained. Verify any vendor's current features and
> pricing at its official page before relying on them.

**Method:** every competitor figure below was fetched from that vendor's own pricing or docs page on 2026-10-22. No figure is from memory, and none is estimated by me. Where a vendor published no usable numbers, the row says **not measured** — it is not zero and not guessed.

**Scope note:** only jiro has been *executed*. Every competitor row is a document review. This is a features-and-pricing comparison, not a benchmark. Ranks are labeled as judgment where they are judgment.

---

## The field — 15 tools, verified pricing

Sorted by lane, then by entry cost per 1K searches.

### Lane A — Hosted web-search APIs (one vendor index, per-query billing)

| Tool | Per 1K searches | Free tier | Notes | Verified |
|---|---|---|---|---|
| **Parallel** | **$1** turbo/fast, $5 basic/advanced | 5,000 req/mo | Cheapest verified hosted rate | yes |
| **Perplexity** | **$1** fast, $5 std | not measured | Billed per request, up to 5 queries each | yes |
| **Bright Data SERP** | **$1.50** PAYG, $1.30 scale | 5,000 req/mo | Proxy-network giant; success-only billing | yes |
| **Exa** | **$4** lite, $7 fast, $12 deep | $10/mo credits | Semantic/neural search | yes |
| **Brave Search API** | **$5** | $5 credits/mo | 50 qps, 99.99% uptime | yes |
| **Linkup** | **$5–6** | 4,000 queries | SOC 2 Type II on all plans | yes |
| **Tavily** | **$7.50** basic, $15 adv | 1,000 credits/mo | Built for LLM agents | yes |
| **Google Custom Search JSON** | $5 | 100/day | **Closed to new customers; ends 2027-01-01** | yes |
| **SerpAPI** | **$25** entry → $1.96 at 54M/mo | 250/mo | Full volume curve published | yes |
| **You.com** | **not measured** | not measured | Pricing page returned sign-in shell only | no |
| **Bing Web Search API** | **not measured** | — | **Microsoft pricing page returns HTTP 404 — appears retired** | no |
| **Kagi** | **not measured** | not measured | Docs page had no rates | no |

### Lane B — Search-as-a-service for *your own* data (index/search infra)

| Tool | Cost | Free tier | Note |
|---|---|---|---|
| **Algolia** | $0.50/1K (Grow), $1.75/1K (Grow Plus) after 10K included | 10K req/mo, 50K records | 99.99% on Elevate only |
| **Meilisearch Cloud** | from $20/mo (~50K searches) | 14-day trial | Self-host is MIT, free, unlimited |
| **Typesense Cloud** | hourly, **no per-search or per-record charge** | free credits | Self-host free |
| **Elastic Cloud** | usage or resource based | trial | 99.95% SLA on higher tiers |

### Lane C — Scraping / content extraction

| Tool | Cost per 1K | Free tier | Note |
|---|---|---|---|
| **ScrapingBee** | **$0.25** (Hobby) → $0.048 (120M tier) | 1,000 credits | Credits vary by feature (JS rendering costs more) |
| **Firecrawl** | ~$3.20 per 10 results | 1,000 credits/mo | Search + scrape + crawl unified |

### Lane D — Self-hosted meta-search

| Tool | Cost | Note |
|---|---|---|
| **SearXNG** | $0 + your infra | AGPL, aggregates engines — **closest structural peer to jiro** |
| **jiro 0.4.0** | $0 marginal + your infra | MIT, aggregates engines, SerpAPI-compatible surface |

---

## Feature matrix

Legend: **Y** = documented/verified · **P** = partial · **N** = not offered · **?** = not measured

| Tool | Multi-engine fallback | Scrape/extract | MCP | Social | SLA | Self-host | Cost/1K |
|---|---|---|---|---|---|---|---|
| **jiro 0.4.0** | **Y** (6 web + 6 plugin) | Y (CSS/JSONPath) | **Y** (16 tools) | **Y** (12 platforms) | **N** | **Y** (MIT) | **$0** |
| SearXNG | **Y** (aggregates ~70) | N | ? | N | N | Y (AGPL) | $0 |
| Brave | N (one index) | P | ? | N | **Y 99.99%** | N | $5 |
| Exa | N | Y | ? | N | ? | N | $4 |
| Tavily | N | P | ? | N | ? | N | $7.50 |
| Parallel | N | ? | ? | N | ? | N | $1 |
| Perplexity | N | P | ? | N | ? | N | $1–5 |
| Bright Data | N | Y | ? | N | ? | N | $1.50 |
| Linkup | N | Y | ? | N | SOC 2 | N | $5–6 |
| Firecrawl | N | **Y** (best-in-class) | ? | N | ? | P | ~$3.20 |
| ScrapingBee | N | Y | ? | N | ? | N | $0.25 |
| SerpAPI | N | P | ? | N | ? | N | $25→$1.96 |
| Algolia | N | N | ? | N | 99.99% (top) | N | $0.50+ |
| Meilisearch | N | N | ? | N | Custom | Y (MIT) | from $20/mo |
| Google CSE | N | N | ? | N | N | N | $5 (**ending**) |

**Read the "MCP" column carefully:** I marked it `?` for every competitor because I did not verify it per-vendor. It would be dishonest to write `N` — several may offer one. Only jiro's 16-tool MCP server is verified, because I ran it.

---

## Ranked: judgment, with basis

Asked to rank, so here is a ranking — stated as my judgment from the data above, not a computed score.

### Ranked by cost efficiency (verifiable)

1. **jiro / SearXNG** — $0 marginal
2. **ScrapingBee** — $0.25/1K at entry
3. **Parallel** — $1.00/1K
4. **Perplexity** — $1.00/1K fast mode
5. **Bright Data** — $1.50/1K
6. **Firecrawl** — ~$3.20
7. **Exa** — $4.00
8. **Brave / Linkup** — $5.00
9. **Google CSE** — $5.00 (ending)
10. **Tavily** — $7.50
11. **SerpAPI** — $25.00 entry

**Caveat that changes this ordering:** jiro's $0 is not free. You absorb the scraping, anti-bot maintenance, and IP reputation that Brave and Bright Data charge you to handle. Ranked purely on the invoice, jiro wins. Ranked on *total cost of ownership*, it is not comparable without knowing your ops capacity.

### Ranked by feature breadth (verified only)

1. **jiro** — multi-engine + scraping + 12 social + MCP, all in one
2. **Firecrawl** — best scraping/crawl, but no multi-engine or social
3. **SearXNG** — broadest engine aggregation (~70), no scraping/social
4. **Exa / Linkup** — strong retrieval + extraction, single index
5. **Everyone else** — single-purpose, single-index

### Ranked by production readiness

1. **Brave** — 99.99% SLA, 50 qps, published docs
2. **Algolia** — 99.99% on Elevate, enterprise contracts
3. **Meilisearch / Typesense / Elastic** — managed with SLAs
4. **Exa / Tavily / Parallel / Linkup / Bright Data** — vendor-staffed, no SLA published
5. **SearXNG** — self-hosted, community
6. **jiro** — self-hosted, **4 GitHub stars, 6,030 lifetime downloads, no SLA**

### Single overall ranking (judgment)

1. Brave · 2. Exa · 3. Parallel · 4. Tavily · 5. Bright Data · 6. Perplexity · 7. Firecrawl · 8. Linkup · 9. SerpAPI · 10. Algolia · 11. Meilisearch · 12. Typesense · 13. ScrapingBee · 14. SearXNG · 15. **jiro**

**jiro ranks last, and the reason is not its features.** It has the broadest verified feature set in the table and the lowest marginal cost. It ranks last because:

- **pre-traction** — 4 stars and ~600 downloads/version vs vendors serving millions of requests
- **no SLA** — cannot be chosen where a contract needs an uptime number
- **76.7% engine substitution** — four in five searches return an index other than the one requested
- **0.3.2 is broken on install** — the previous release cannot start, which is a trust problem independent of features

If the ranking were "features per dollar," jiro would be **#1**. It is not, because a buyer also weighs whether the thing runs, whether it is maintained, and whether anyone else uses it.

---

## Market shifts found while verifying

These came out of the pricing pages and are not in the earlier rubric:

- **Google Custom Search JSON API is closed to new customers and terminates 2027-01-01.** One of the two biggest-name options is exiting. That is the single largest opportunity in this market right now.
- **Bing Web Search API's pricing page returns HTTP 404** — consistent with Microsoft retiring the standalone product.
- **Agent-native search is now its own lane.** Parallel, Linkup, Exa, and Tavily all market explicitly to AI agents/RAG, at $1–7.50 per 1K. This is where new entrants are competing, and where jiro's MCP server would position it.
- **Prices span 25×** for superficially similar "search API" products ($0.25 to $25 per 1K). Any claim that one is "cheapest" is only true against a specific tier and volume.

---

## What would make this a benchmark

Rank would stop being judgment if I had: API keys for 3+ competitors, a fixed 200-query labeled set, the same machine, and blinded relevance judging scoring latency, result counts, and answer quality. None of that is possible here — no competitor key exists on this machine.

**jiro's executed numbers** (the only measured rows in this document): 0.4.0 is 30/30 usable, 3057 ms mean, 76.7% substitution, 8.5 mean rows. 0.3.3 was 0/30 (unparseable JSON). 0.3.2 was 0/30 (crashes at import).

---

*Sources, all fetched 2026-10-22: [Brave](https://brave.com/search/api/) · [Exa](https://exa.ai/pricing) · [Tavily](https://docs.tavily.com/documentation/api-credits) · [Firecrawl](https://www.firecrawl.dev/pricing) · [SerpAPI](https://serpapi.com/pricing) · [Perplexity](https://docs.perplexity.ai/getting-started/pricing) · [Parallel](https://parallel.ai/pricing) · [Linkup](https://www.linkup.so/pricing) · [Bright Data](https://brightdata.com/products/serp-api) · [ScrapingBee](https://www.scrapingbee.com/pricing/) · [Algolia](https://www.algolia.com/pricing) · [Meilisearch](https://www.meilisearch.com/pricing) · [Typesense](https://cloud.typesense.org/) · [Google CSE](https://developers.google.com/custom-search/v1/overview) · jiro figures: this repo, measured.*
