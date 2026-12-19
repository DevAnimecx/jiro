# Where to play: low-competition, high-willingness-to-pay fields

Filter used for every idea below, in this order:
1. **Is someone legally required to buy it?** (Regulation creates budgets; enthusiasm does not.)
2. **Can a big incumbent follow us here?** (If Brave/Exa can copy it in a quarter, it's not a field.)
3. **Does jiro already own the hard part?** (~23,000 lines of verification/research/graph/runtime code exists — verified in this repo.)
4. **Will they pay per seat, per year, or per audit?** (Recurring, painful-to-rip-out.)

Ideas that fail any filter are cut. That's why this list is short.

---

## The single best opportunity: AI Act Article 12 search-provenance compliance

**This is the one.** Everything else here is secondary.

### Why it's a real market, not a guess

The EU AI Act is phased and dated. Verified from the official tracker (updated 2026-08-31):

- **2 Aug 2026** — the remainder of the Act starts applying
- **2 Dec 2027** — **Chapter III Sections 1–3 apply to high-risk AI systems** (Annex III)
- **2 Aug 2028** — same for Annex I high-risk

**Article 12 (Record-Keeping)** requires high-risk systems to "technically allow for the automatic recording of events (logs)" over the system's lifetime. For Annex III point 1(a) systems, the *minimum* required logging is:

- (a) period of each use (start and end timestamps)
- **(b) "the reference database against which input data has been checked by the system"**
- **(c) "the input data for which the search has led to a match"**
- (d) identification of the natural persons who verified results

**Article 19** requires providers to retain those logs **at least six months**.

Read (b) and (c) again. **That is a legal requirement to log retrieval provenance: which source was searched, and which input matched.** In an AI system that retrieves documents, "the reference database" *is* the search layer. Today that layer is a black box from Brave, Exa, or Tavily — and a hosted vendor cannot give you logs it does not keep.

### Why competitors can't take this

- **Brave / Exa / Tavily / Perplexity** — architecturally disqualified. They'd have to log every customer's queries *for the customer's* compliance audit, on the customer's terms, with the customer's retention. That means becoming a data processor with audit obligations. Their business model is the opposite.
- **Algolia / Meilisearch / Typesense** — could log their own index, but they *only* search your ingested corpus. They can't produce provenance for external web retrieval, which is where agents actually go.
- **SearXNG** — no provenance model, no commercial entity, no support contract. Nobody signs a compliance contract with a community project.
- **OpenAI / Anthropic** — won't sell you an on-prem, audit-logged retrieval layer as a standalone product.

**Nobody is positioned. The requirement is dated. The buyer is legally exposed.** That combination is rare.

### What to sell

Not a search API. A **retrieval compliance layer**:

```
jiro provenance --export-a12 --system-id HR-2027-014
→ append-only log: timestamp, query, source retrieved, engine/provenance,
  match decision, operator identity, retention lock (>= 6 months)
```

Concretely, three SKUs:

1. **Provenance Log** (per-node annual) — the Article 12(3) log, exportable, tamper-evident, retention-locked. This is the wedge.
2. **Audit Pack** (per audit) — a generated evidence bundle for a notified body: logs + methodology + model/version manifest. Sell it annually *and* per examination.
3. **Air-gapped deployment** (annual + support) — the same, fully offline, for defense/health/finance.

### Why jiro already owns the hard part

Verified in this repo, not aspirational:

| Subsystem | Lines | Relevance |
|---|---|---|
| `jiro/verification/` | 2,300 | claim→evidence checking |
| `jiro/research/` | 3,494 | multi-step sourced research |
| `jiro/graph/` | 1,703 | budgeted query graphs with citation packets |
| `jiro/runtime/` | 4,621 | durable tasks, retries, lifecycle |
| `jiro/memory/` | 6,228 | persistent context |
| `jiro/orchestration/` | 2,533 | multi-agent coordination |
| **Total** | **~23,000** | already built |

Plus, from this session: `status: "partial"` + exit 3 now records **when a result came from a different source than requested**. That was the bug I fixed. **It is the product.** No competitor tells a customer "this answer came from a source you didn't ask for." In a compliance context that disclosure *is* the audit trail.

### Brutal honesty about the risk

This is a **long sales cycle with a hard deadline**. Buyers are enterprises and public bodies; procurement takes 6–18 months. To matter by Dec 2027 you need the first pilot signed in **Q1–Q2 2027**, which means the product must be demonstrable by **end of 2026**. That is aggressive but real — and the deadline is not yours to move.

Also: you cannot become a notified body, and you should not try. Sell the *evidence*, not the certification.

---

## Second opportunity: the Google CSE migration (short, tactical, cash now)

Google Custom Search JSON API is **closed to new customers and terminates 2027-01-01**. Every integration must move. `/search.json` already matches SerpAPI's response shape — verified live in this session.

**Sell:** a migration service + drop-in compatibility layer. Paid onboarding, not a subscription. This is the only idea here with revenue in **weeks**, because the deadline is 2 months out and the work is bounded.

**Why low competition:** incumbents want you to adopt *their* API and rewrite. Jiro's pitch is "change your base URL and your params, keep your response parser."

---

## Third: private-corpus federation for regulated industries

The gap in the verified market matrix: hosted APIs search the open web but not your documents; Algolia/Meilisearch search your documents but not the web. **Nobody does both with one provenance trail.**

**Who pays:** law firms (case law + open web), pharma (regulatory filings + literature), banks (internal policy + market data), insurance.

**Why jiro:** multi-engine + structured extraction + `jiro/graph/` + the provenance log from opportunity #1. It's a superset of opportunity #1 with a higher price point and a narrower buyer.

**Risk:** every one of those verticals already has a specialist. You'd be entering as a generalist. Only pursue *after* #1 lands a reference customer.

---

## Ideas I considered and rejected

Stated so you don't spend time on them:

| Idea | Why rejected |
|---|---|
| **Beat Brave/Exa on search quality** | Requires owning an index. You scraped 76.7% substituted results — you cannot win this. |
| **Cheaper search API** | Race to the bottom. Parallel is already $1/1K; you cannot undercut to zero and pay rent. |
| **MCP tool marketplace** | MCP is the *channel*, not the product. Tools are free; nobody pays for a connector. |
| **"AI research assistant"** | Crowded with funded players (Perplexity, Exa, Tavily). No structural edge. |
| **Selling the graph/orchestration layer alone** | Real tech, no buyer with a budget line item yet. It's an ingredient, not a SKU. |
| **Certification / becoming a notified body** | Regulatory, capital-intensive, not a software business. |

---

## Ranking by (money × low competition × speed to revenue)

| Field | Competition | Buyer urgency | Revenue speed | Verdict |
|---|---|---|---|---|
| **AI Act Art. 12 provenance** | **Very low** | **Legally forced, Dec 2027** | Slow (12–18mo) | **Bet the company here** |
| **Google CSE migration** | Low | Forced, Jan 2027 | **Fast (weeks)** | Fund the above |
| **Private-corpus federation** | Medium | High | Slow | Second act |
| Air-gapped deployment | Low | High | Medium | Attach to #1 as a SKU |

---

## The 90-day starting move

1. **Ship `jiro provenance --export-a12`** mapping Article 12(3)(a)–(d) to jiro's existing logs. Most of the data already exists; the work is the export format, retention lock, and tamper-evidence.
2. **Publish the Article 12 mapping document** — clause by clause, showing how jiro satisfies each. This is the sales asset; buyers' compliance teams will read it before they talk to you.
3. **Sign one design partner** in a regulated EU vertical — free or cheap, in exchange for a case study and the right to cite them.
4. **Run the CSE migration offer in parallel** for near-term cash.

**The one-line pitch:** *"The EU requires you to log which source your AI retrieved each answer from, starting December 2027. Every search API you could use keeps that in a black box. Jiro hands you the log — and it runs on your own hardware."*

---

*Sources: EU AI Act [Article 12](https://artificialintelligenceact.eu/article/12/), [Article 19](https://artificialintelligenceact.eu/article/19/), [implementation timeline](https://artificialintelligenceact.eu/implementation-timeline/) (updated 2026-08-31) · [Google CSE](https://developers.google.com/custom-search/v1/overview) · competitor pricing and jiro measurements from `JIRO_MARKET_RANKING.md`, verified 2026-10-22.*
