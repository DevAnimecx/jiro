# Jiro vs 10 Search Tools — Rubric Comparison

> **Historical internal snapshot (2026-10-22, Jiro 0.4.0 era).** Superseded by Jiro 0.6.3
> (9 search engines, 12 social platforms, 29 MCP tools, MIT). Jiro counts and vendor
> details below are dated (for example, the MCP server now ships 29 tools, not 16).
> Verify any vendor's current features and pricing at its official page.

**This is a document review, not a benchmark.** No competitor was executed. Every competitor column is built from that vendor's own published documentation, fetched on 2026-10-22. Cells I could not verify are marked **not measured** — they are not zero, not estimated, and not inferred from marketing copy.

**Jiro's column is different in kind:** it comes from measured runs against `jirosearch` on this machine (the 8-phase stress test and the fix work in this repo). Where jiro's own number is a measured failure, it is recorded as a failure.

> If you want a real head-to-head benchmark, it requires API keys for the competitors. None are present on this machine.

---

## The honest headline

**Jiro cannot be fairly ranked against these 10 on the criteria that matter most to a buyer, because it is a different kind of product.**

- Jiro is **local-first and self-hosted**: you run it, it scrapes engines directly, there is no per-query fee and no vendor SLA.
- 8 of the 10 competitors are **hosted APIs**: someone else's infrastructure, per-query pricing, uptime guarantees.
- The remaining are **self-hosted metasearch** (SearXNG) or **free endpoints** (DuckDuckGo).

Scoring all of them on "cost per 1,000 searches" flatters jiro (it is $0 marginal) and hides what you actually pay for a hosted API: someone else carrying the scraping, anti-bot, and uptime burden. That trade-off is stated explicitly below rather than collapsed into one number.

---

## Pricing — measured from vendor pages

All figures fetched 2026-10-22 from the vendors' own pricing/docs pages. "Per 1K" is the effective rate, not the sticker tier price.

| Tool | Model | Entry paid tier | Cost per 1K searches | Free tier | Source |
|---|---|---|---|---|---|
| **jiro** | Self-hosted, MIT | n/a | **$0 marginal** + your infra & IP reputation | Free (MIT) | repo `pyproject.toml` |
| **Brave Search API** | Hosted | Prepaid credits | **$5.00** | $5 credits/month | brave.com/search/api |
| **Exa** | Hosted | $10 credits | **$4** lite/instant, **$7** auto/fast, **$12** deep | $10 credits, refreshes monthly | exa.ai/pricing |
| **Tavily** | Hosted | Project $30/mo (4k) | **$7.50** basic, **$15.00** advanced | 1,000 credits/mo | docs.tavily.com |
| **Firecrawl** | Hosted | Hobby $16/mo (5k) | ~**$3.20**/10 results (2 credits) | 1,000 credits/mo | firecrawl.dev/pricing |
| **SerpAPI** | Hosted | Starter $25/mo | **$25.00** entry → **~$1.96** at 54M/mo | 250 searches/mo | serpapi.com/pricing |
| **Perplexity Search** | Hosted | n/a | **$5.00** standard, **$1.00** fast | not measured | docs.perplexity.ai |
| **You.com** | Hosted | not measured | **not measured** | not measured | page returned no pricing |
| **Bing Web Search API** | Retired | — | **not measured** | — | Microsoft pricing page 404s |
| **DuckDuckGo Instant Answer** | Free endpoint | n/a | $0 | Free | not measured — see below |
| **SearXNG** | Self-hosted, AGPL | n/a | **$0** + your infra | Free | not measured — see below |

**Reading the price column honestly:** SerpAPI at $25/1K entry and $1.96/1K at 54M/mo shows how much volume pricing swings the answer. Quoting a single "cheapest" would be misleading. At jiro's realistic self-hosted scale the comparison is $0 marginal against $4–$7.50 per 1K — but jiro's cost moves to *you* absorbing anti-bot maintenance and IP blocks.

### Why the last three are "not measured"

- **You.com** — the pricing page returned only a sign-in shell. No numbers to cite, so none are cited.
- **Bing Web Search API** — Microsoft's pricing page returns **HTTP 404**. A dead pricing page is itself the finding: this API is no longer purchasable as a standalone product.
- **DuckDuckGo / SearXNG** — both are free, but I did not verify their current rate limits, result-count ceilings, or whether DDG's Instant Answer API still returns general web results. Marked unmeasured rather than assumed.

---

## Capability rubric

Cells are **measured** (jiro, from this repo/session) or **documented** (competitor, from vendor docs) or **not measured**.

| Criterion | jiro (measured) | Hosted APIs (documented) | Notes |
|---|---|---|---|
| **Deployment** | Self-hosted, local-first, MIT | Vendor-hosted SaaS | jiro needs no account; APIs need keys |
| **Marginal cost** | $0 | $1.96–$25.00 / 1K | jiro's cost is infra + IP reputation |
| **Engine access** | 6 web engines + 6 plugin engines (arxiv, github, google_scholar, hackernews, reddit, wikipedia) | Vendor's own index, single source | jiro aggregates; APIs are one index |
| **Engine substitution transparency** | **Now explicit** — `status: "partial"`, exit code 3, names requested vs served | n/a (single index, no substitution) | This was the bug I fixed; before the fix jiro reported `success` on a swapped engine |
| **Multi-engine fallback** | Yes, with per-engine skip reasons | n/a | Competitors don't fall back — they fail |
| **Structured extraction** | Yes (CSS/JSONPath recipes) | Firecrawl, Exa: yes | Tavily/Brave: partial |
| **MCP server** | Yes, 16 tools | not measured per-vendor | Differentiator for agent use |
| **Social platforms** | 12 (documented in repo) | Mostly not offered | Reddit/Twitter/TikTok etc. |
| **Rate limits** | Your IP's limits; jiro hits bot walls | Documented per tier (e.g. Brave 50 qps) | jiro's is the harder problem |
| **Uptime SLA** | None (self-hosted) | Vendor SLAs, e.g. Brave 99.99% | Real trade-off, not a jiro win |
| **Legal/compliance** | Built-in robots.txt handling; SSRF guard verified working in stress test | Vendor-dependent | jiro blocked `http://[::1]:9999` in testing |
| **Search quality / relevance** | **Not measured** | **Not measured** | Would need a labelled query set and human or LLM judging. No vendor's marketing claim is a substitute |

---

## What jiro's own measurements actually show

These are from the 8-phase stress test (154 cases) and the subsequent fix work in this repo. They are the only rows in this document backed by execution.

| Finding | Status |
|---|---|
| Silent engine substitution (67% of 90 searches served a different engine, reported `success`) | **Fixed** — now `status: "partial"` + exit 3 |
| Non-ASCII query crash (`UnicodeEncodeError`, cp1252) | **Fixed** — UTF-8 stdio + `legacy_windows=False` |
| `jiro keys list` / `jiro usage` hang forever | **Fixed** — fast exit 2 |
| `--json` emitted invalid JSON (Rich line-wrapping) | **Fixed** — direct `stdout` write |
| `doctor` false "no internet" (probed only `8.8.8.8:80`) | **Fixed** — multi-endpoint probe |
| Scrape hangs indefinitely (no per-request timeout) | **Fixed** |
| Phantom `mock` engine advertised then 422s | **Fixed** — config validation (keeps real plugin engines) |
| SQL injection / XSS handling | **Passed** — parameterized, not reflected |
| SSRF guard (loopback blocked) | **Passed** |
| Malformed/oversized API payloads | **Passed** — 422, no OOM |
| Full test suite, fixed branch | **1501 passed, 2 failed** (both failures pre-existing on `main`) |
| Search relevance vs competitors | **Not measured** |

**The uncomfortable part:** before the fixes, jiro's headline behavior was *returning the wrong engine's results while claiming success in 67% of searches*. Any "score" of jiro against a hosted API taken before those fixes would have been measuring the bug. That is why the rank below is qualified.

---

## Brutal score (stated as a judgment, not a measurement)

I was asked to score brutally. Here is the honest version: **a single ranked score is not defensible from document review**, so I give the judgment with its basis and its limits.

| Band | Tools | Basis |
|---|---|---|
| **Best fit for "I want an API and someone else's uptime"** | Brave ($5/1K, 50 qps, 99.99%), Exa ($4/1K lite) | Cheapest verifiable hosted rates with published SLAs |
| **Best fit for agent/RAG pipelines** | Tavily, Exa, Perplexity | Purpose-built for LLM consumption; documented token/credit models |
| **Best fit for "I want zero marginal cost and control"** | **jiro**, SearXNG | Self-hosted, MIT/AGPL, no per-query fee |
| **Weakest verifiable position** | Bing Web Search API, You.com | Pricing page 404 / no published pricing — cannot be evaluated as a purchase |
| **Highest-volume economics** | SerpAPI (~$1.96/1K at 54M/mo) | Only vendor publishing a full volume curve |

**Where jiro genuinely loses:** uptime SLA (none), rate-limit resilience (it hits bot walls — Google returned 429 and captchas throughout testing), and search relevance (unmeasured, and its engines are scraped rather than licensed). For a production system needing a contractual uptime number, jiro is the wrong choice and no amount of feature comparison changes that.

**Where jiro genuinely wins:** $0 marginal cost, no vendor dependency, multi-engine fallback that competitors structurally cannot offer, 12 social platforms, an MCP server, and now honest result attribution.

**What would make this a real benchmark:** API keys for Brave, Exa, Tavily, SerpAPI, Perplexity, and Firecrawl; a fixed query set (say 200 queries across 5 shapes); the same machine; scoring latency, result-count, and relevance by a blinded judge. None of that is possible without the keys.

---

## Measured: 0.3.3 (committed main) vs 0.4.0 (with fixes)

This part **is** a benchmark — same machine, same harness (`C:\temp\jiro_bench\bench.py`), same 5 query shapes × 6 engines × 1 repeat = 30 runs each, run back to back on 2026-10-22. Raw JSON: `C:\temp\jiro_bench\base.json` and `fixed.json`.

| Metric | 0.3.3 (main) | 0.4.0 (fixed) |
|---|---|---|
| Runs that produced usable output | **0 / 30** | **30 / 30** |
| Failure mode | `invalid_json` × 30 | none |
| Exit codes observed | `0` × 30 (all claimed success) | `0` × 7, `3` × 23 |
| Latency mean | n/a (output unusable) | 2911 ms |
| Latency p95 | n/a | 3635 ms |
| Latency max | n/a | 4514 ms |
| Exact engine served | unknown (unparseable) | 7 / 30 |
| Substituted engine | unknown (unparseable) | 23 / 30 (**76.7%**) |
| Runs with results | unknown | 30 / 30 |
| Mean rows returned | unknown | 8.5 |

### What this actually proves

**The `--json` corruption is total, not occasional.** 30 of 30 baseline runs produced output that `json.loads` rejects (`Invalid control character at: line 24 column 67` on a direct reproduction). Every one exited **0**, so a script checking only the exit code would treat 30 corrupt responses as 30 successes. The fixed build parses 30/30.

**The substitution rate is 76.7%, higher than the 67% in the original stress test.** Only 7 of 30 searches were served by the engine requested. This is now *visible* — 23 runs exit **3** and carry `status: "partial"` — where before it was invisible. The underlying engine situation has not improved; the *reporting* has.

### Two confounds I will not paper over

1. **Latency is not comparable between builds.** The baseline mean is unavailable because its output was unparseable, so the 2911 ms figure measures only the fixed build. Do not read it as "0.4.0 is faster."
2. **The fixed build looks 20× faster on the worst case (67s → 4.5s) but most of that is the scrape timeout, not a speedup.** Baseline baidu took 58–67 s on every shape; fixed baidu takes ~2.9 s. The old build was *waiting* on engines with no timeout; the new one fails fast and falls back. Real elapsed time improved, but the engines themselves did not get faster — and jiro now returns a substitute engine's results sooner rather than the requested engine's results slowly. That is a behavior change to weigh, not a pure win.

**On relevance, this benchmark says nothing.** It measures parseability, latency, exit-code honesty, substitution rate, and row counts. Whether the returned rows are *good* requires a labelled query set and blinded judging, which was not done here.

## Market position — validated 2026-10-22

Facts verified today against PyPI, GitHub, and live runs. Nothing here is inferred from marketing copy.

### Version and release state

| Fact | Value | Source |
|---|---|---|
| Current version | **0.4.0** | `pyproject.toml`, `jiro --version` |
| 0.4.0 on PyPI | **Yes — uploaded 2026-10-22** | pypi.org/pypi/jirosearch |
| 0.4.0 package size | 729 KB (0.3.2 was 439 KB, +66%) | PyPI file metadata |
| Requires Python | >=3.11 | PyPI |
| License | MIT | PyPI |
| Total PyPI downloads (lifetime, all versions) | **6,030** | pepy.tech API |
| GitHub stars / forks / open issues | **4 / 0 / 0** | `gh api repos/DevAnimecx/jiro` |

### Three-way measured comparison (same harness, same machine, same day)

30 runs each: 5 query shapes × 6 engines. Raw JSON: `v032.json`, `base.json`, `v040.json` in `C:\temp\jiro_bench\`.

| Metric | PyPI **0.3.2** | main **0.3.3** | PyPI **0.4.0** (clean venv) |
|---|---|---|---|
| Usable output | **0 / 30** | **0 / 30** | **30 / 30** |
| Failure mode | `crash` × 30 | `invalid_json` × 30 | none |
| Fails at | **import** (cannot start) | output parse | — |
| Exit codes | `1` × 30 | `0` × 30 (false success) | `0` × 7, `3` × 23 |
| Latency mean | n/a | n/a | 3057 ms |
| Substitution rate | n/a | n/a | 76.7% |

### The finding that matters most

**0.3.2 does not run at all on a clean install.** `pip install jirosearch==0.3.2` resolves `selectolax 1.0.2`, which removed the `modest` backend; 0.3.2 still does `from selectolax.parser import HTMLParser`, so the CLI dies at import:

```
ImportError: Modest backend is deprecated since selectolax 1.0.
```

Verified in an isolated venv. **0.3.2 was uploaded 2026-09-26 and has been broken for roughly four weeks** for anyone installing fresh — it only worked for users with an older selectolax already pinned.

0.4.0 in a **separate clean venv** resolves the *same* selectolax 1.0.2 and starts cleanly. The fix is real and shipped, not just local to this machine.

### What this means for market position

**Validated strengths**
- **The SerpAPI-compatibility claim is structurally real.** `GET /search.json` accepts `q`/`engine`/`num`, and returns SerpAPI's shape: `search_metadata`, `organic_results`, `knowledge_graph`, `pagination`. A client built against SerpAPI's response format has a genuine drop-in path.
- **Self-hosted with $0 marginal cost** against $4–$25 per 1K for hosted competitors.
- **0.4.0 fixed a total-install failure**, not a cosmetic bug. That is the single highest-value change in this release.

**Validated weaknesses**
- **4 stars, 0 forks, 6,030 lifetime downloads across ~10 versions (~600/version).** This is pre-traction. It is not a drop-in replacement the market has adopted; it is a project trying to become one.
- **76.7% engine substitution.** Four of every five searches return a different engine's index than requested. Now honestly labeled, but the underlying capability gap remains: jiro's engines are scraped, so Google returns 429/captcha and gets bypassed most of the time.
- **No uptime SLA.** Competitors publish 99.99%; jiro publishes nothing, because there is no vendor.
- **Search relevance is unmeasured**, so no claim of quality parity with Brave/Exa/Tavily is supportable.
- **The "drop-in" claim is untested against real SerpAPI clients.** I verified the endpoint and shape; I did not run a SerpAPI SDK against it. Compatibility beyond the response shape is unverified.

**Honest positioning:** jiro is an early-stage, self-hosted, MIT-licensed SerpAPI-compatible search API with real structural compatibility and a working 0.4.0. It is **not** yet a market-adopted alternative — the adoption numbers are three orders of magnitude below the incumbents, and its engine fidelity is the weakest part of the product. The 0.4.0 release is a genuine step (it fixed a build that could not start), but positioning it as a peer of Brave/Exa/Tavily is not supported by any measurement in this document.

## Version question (0.3.2 / 0.3.3 / 0.4.0)

You asked to score 0.3.2 against 0.4.0. The state on this machine:

| Version | Where | Runnable? |
|---|---|---|
| **0.3.2** | PyPI (uploaded 2026-09-26) | **Installs, but crashes at import** on a clean venv |
| **0.3.3** | committed `main` (`e60207a`) | Yes — but emits unparseable `--json` |
| **0.4.0** | PyPI (uploaded 2026-10-22) | **Yes** — verified in an isolated venv |

**Correction to an earlier claim in this document.** I previously wrote that 0.3.2 "does not exist." That was wrong: I inferred it from the reverted git commit (`e8f1d34` → `985f74b`) and did not check PyPI. **0.3.2 was released to PyPI on 2026-09-26.** It has now been installed and benchmarked — see the market position section, where it is 0/30 because it fails at import. The correction strengthens rather than weakens the point: 0.3.2 exists, is downloadable right now, and does not work.

---

*Sources (all fetched 2026-10-22):*
- [Brave Search API](https://brave.com/search/api/)
- [Exa pricing](https://exa.ai/pricing)
- [Tavily API credits](https://docs.tavily.com/documentation/api-credits)
- [Firecrawl pricing](https://www.firecrawl.dev/pricing)
- [SerpAPI pricing](https://serpapi.com/pricing)
- [Perplexity API pricing](https://docs.perplexity.ai/getting-started/pricing)
- jiro figures: this repo, this session (`JIRO_STRESS_REPORT_20261021_232449.md`)
