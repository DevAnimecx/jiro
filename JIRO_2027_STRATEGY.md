# How jiro can become #1 by 2027

**The uncomfortable premise first.** Jiro cannot win the search-API market by being a better search API. Brave, Exa, Google, and Bing own indexes jiro scrapes. You cannot out-index the party that owns the index, and every dollar spent trying buys a worse version of an incumbent. The 76.7% substitution rate measured in this repo is not a bug to grind down — it is the *permanent* structural consequence of not owning an index.

So the strategy is not "become Brave." It is: **stop competing as a search API, and become the layer that search APIs cannot become.**

---

## The gap in the market (verified, not assumed)

Three things are true right now, each confirmed from primary sources on 2026-10-22:

**1. A major incumbent is exiting.** Google Custom Search JSON API is *closed to new customers* and terminates **2027-01-01**. Bing's Web Search API pricing page returns **HTTP 404**. Two of the biggest-name options are leaving the field within the planning horizon. That is a migration wave with a date on it.

**2. The market split into two incompatible camps.** Hosted APIs (Brave, Exa, Tavily, Parallel, Perplexity) own an index and charge $1–25 per 1K, and cannot run on a private network, cannot be audited, and hold your queries. Index-infra (Algolia, Meilisearch, Typesense) requires you to *have* the corpus already. **Nothing does both**, and nothing bridges them.

**3. Agents became the buyer, and MCP became the socket.** MCP is now supported by Claude, ChatGPT, VS Code, and Cursor — one integration, four distribution channels. Jiro already ships **18+ MCP tools**, verified in this repo.

**The four things nobody in the matrix does at once:**

| Capability | Who has it | Who's missing it |
|---|---|---|
| Search an external index | everyone | — |
| Search **your private corpus** | Algolia/Meili (but you must ingest first) | every search API |
| **Auditable provenance** (which engine, which page, which fetch) | — | **everyone** |
| **Federated / multi-source with honest attribution** | SearXNG, weakly | all hosted APIs |

---

## The out-of-the-box positioning

> **"Search infrastructure you can prove."**

Not "another search API." The category jiro can *own* is **verifiable, self-hosted, federated search for regulated and air-gapped AI workloads.** That is a real market — legal, health, finance, defense, EU public sector — where you cannot send queries to a third party, cannot accept an unverifiable answer, and cannot ship a model that cites a source it cannot prove.

**Why jiro is the only tool that fits:**

- **It runs offline.** $0 marginal, no third-party data egress. Brave/Exa/Tavily structurally cannot compete here — it is not a pricing decision, it is their architecture.
- **It has provenance machinery already built** — `jiro/verification/`, `jiro/research/`, `jiro/graph/`, plus `plan_search` (dry-run cost estimate) and `compare_engines`. A hosted API cannot tell you *why* it returned a source, because it does not want you looking inside its index.
- **It federates with honest attribution.** The substitution bug I fixed in this session turned `status: "success"` into `status: "partial"` + exit 3. That "flaw" is the selling point: **jiro is the only search tool that tells you when it answered with a different source than you asked for.** In a compliance context, that disclosure is worth more than a faster index.

The competitors' weaknesses become jiro's moat: they cannot audit themselves, because their value is the sealed index.

---

## The four moves

### Move 1 — Win the Google CSE migration, on a deadline

Google CSE dies 2027-01-01. Thousands of integrations must move. Lead with a **drop-in migration**: `/search.json` already accepts `q`/`engine`/`num` and returns SerpAPI's response shape (`search_metadata`, `organic_results`, `knowledge_graph`) — verified live in this session. Ship a documented param-mapping table and a one-command importer. Nobody else is positioned to catch this wave with a compatible surface *and* no vendor lock-in.

**Why it wins:** the migration is forced and dated. Being the cheapest-arm-to-port option beats being the best product.

### Move 2 — Launch "Verified Sources" as a standalone product

Turn the provenance subsystems into the headline feature, not an internal detail.

```
jiro verify "claim" --sources 3 --require-citations
→ returns the claim, each supporting source, the engine that served it,
  the fetch timestamp, and an explicit confidence — or "insufficient evidence"
```

The differentiator is the **refusal**. Every competitor will return something. Jiro should be the one that says *"I could not verify this"* — and show its work. That is exactly what a regulated buyer needs and what a sealed-index vendor cannot credibly offer.

**Why it wins:** it reframes "can't match Google's index" from a weakness into the reason you're choosing it.

### Move 3 — Make MCP the distribution, not a feature

18 tools exist. One integration buys Claude + ChatGPT + VS Code + Cursor. Publish to every MCP marketplace, and lead with the three tools no competitor offers: `plan_search` (cost estimate *before* you spend), `compare_engines` (see the disagreement between sources), `search_graph` (budgeted, cited research).

**Why it wins:** it is the only channel where a 4-star project and a Series-C vendor stand the same distance from the user.

### Move 4 — Own "self-hosted search for AI," explicitly

Publish a real TCO comparison against Algolia/Exa/Tavily — including honest ops cost. The pitch: *"$X/month of your infra vs $Y/1K queries, and your data never leaves."* Ship a `docker compose up` that works in one command, an air-gapped install path, and a Helm chart. Meilisearch and Typesense proved self-hosted search has a market; neither does external web search. SearXNG does web search but has no API product, no MCP, no provenance.

---

## What must be fixed first (blocking, in order)

Nothing above works until these are true. All measured in this session.

| # | Blocker | Why it blocks the strategy |
|---|---|---|
| 1 | **76.7% engine substitution** | "Verified sources" is indefensible when 4-in-5 searches answer with a different engine. Now *disclosed* (good) but must be *reduced*. |
| 2 | **Google returns 429/captcha** | The compliance customer will run this on a datacenter IP. Needs a documented proxy story or a licensed fallback index. |
| 3 | **0.3.2 crashes at import** | A released version that cannot start destroys trust. Cut a deprecation pin so `pip install jirosearch==0.3.2` cannot silently land. |
| 4 | **4 stars, ~600 downloads/version** | Distribution is the actual constraint. Move 3 exists to fix this. |
| 5 | **No uptime SLA** | For self-hosted, replace with a *reliability contract*: published failure modes, timeouts, degraded-mode behavior. |
| 6 | **Relevance unmeasured** | Build a public, reproducible eval set. Being the only vendor publishing honest relevance numbers is itself positioning. |

---

## What would make the rank real

The #1 claim is unfalsifiable until there's a scoreboard. The single highest-leverage 2027 asset is **a public benchmark jiro publishes and others can re-run** — the harness already exists at `C:\temp\jiro_bench\bench.py`, and it emits raw JSON for exactly this reason.

Publish: fixed query set, latency, result counts, substitution rate, cost, and failure modes — for jiro *and* every competitor, with the raw data. If jiro loses on relevance (likely against Brave/Exa), publish that number anyway.

**A vendor that publishes a benchmark it loses is the only kind whose wins are credible.** That is how a 4-star project becomes the reference implementation — not by out-indexing Google, but by being the one telling the truth about what search actually costs and what it actually returns.

---

## Realistic 2027 outcome

- **#1 overall search API:** not achievable. Index ownership decides it.
- **#1 in self-hosted/private search for AI:** **achievable**, and largely uncontested.
- **#1 in search provenance/verifiability:** **achievable**, and nobody is competing.
- **#1 in MCP-native search:** **achievable** — jiro already has more tools than any peer.

Chasing the first is how the project stalls. The other three are open, and two of them are open because the incumbents are *structurally* unable to enter.

---

*Sources: [MCP introduction](https://modelcontextprotocol.io/introduction) · [Google CSE overview](https://developers.google.com/custom-search/v1/overview) · competitor pricing and jiro measurements as recorded in `JIRO_MARKET_RANKING.md` and `JIRO_COMPETITIVE_RUBRIC.md`, all verified 2026-10-22.*
