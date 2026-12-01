# Trust Graph + Source Reputation

Not every source is equal. Jiro keeps a rolling reputation for each domain and
a graph of which domains corroborate or contradict each other. The score is not
a truth probability and it is not a hand-set tier: it is a Beta posterior over
observations Jiro actually made.

```
domain ──corroborates── domain
   │                       │
   └──contradicts──────────┘
```

Everything lives in the same SQLite database as the rest of memory — `jiro.db`
by default, or the file named by `memory.database_path`. No Redis, no Postgres,
no external service.

## The four signals

| Signal | Meaning | Source |
|--------|---------|--------|
| `accuracy` | Share of comparisons where the domain agreed with independent sources | claim text overlap |
| `freshness` | How recent the material is, 30-day half-life | result dates |
| `consistency` | Share of comparisons that did not contradict | claim numbers |
| `corroboration` | Share of comparisons that were agreements | independent domains |

The posterior starts at `Beta(2, 2)` (mean 0.5). A good observation adds to
`alpha`, a bad one to `beta`. The score is `alpha / (alpha + beta)`.

Claims are compared lexically: two claims need a token Jaccard similarity of at
least 0.5 to be related. If the text is similar but the numbers disagree (for
example `$4.2B` versus `$2.1B`), the pair is a contradiction rather than a
corroboration. A domain does not corroborate itself: repeated claims from one
domain are never counted as independent support.

The result is evidence about *agreement*, which is what a reputation system can
observe without a ground-truth feed. Two sources can agree and both be wrong;
the docs say so instead of hiding it.

## How scores move

Automatic evidence is bounded, so one query cannot move a domain far:

- `quality >= 0.55` → `good`, weight at most `0.9`
- `quality <= 0.45` → `bad`, weight at most `0.9`
- in between → no observation is recorded

A domain that appears alone in a result set is not recorded at all: accuracy is
unobservable without a second independent source, and merely appearing is not
evidence of being right.

A domain that contradicts three independent sources accumulates three negative
edges and a bad observation. Its score drops below the prior; the domains it
contradicted keep their positive evidence.

## CLI

Ranked report with 95% intervals:

```bash
jiro trust --report
jiro trust --report --days 7 --limit 10
jiro trust --report --json
```

One domain, with its four signals and graph edges:

```bash
jiro trust techcrunch.com
```

Manual override, persisted and used by `web_query` trust filters:

```bash
jiro trust --set example.com --score 0.3 --reason "known low quality"
jiro trust --clear example.com
```

The report is a `rich` table:

```
                        Top reliable sources (last 30 days)
 #  Domain             Score   95% CI         n   Verified  Source
 1  techcrunch.com     0.874   0.70–0.96      20  3         observed
 2  yourstory.com      0.851   0.66–0.95      18  1         observed
 3  example.com        0.300   0.30–0.30       0  0         override
```

A manual override reports a zero-width interval because it is a decision, not a
sample. Observations keep accumulating underneath, so `--clear` reveals what
the evidence says now.

## REST

Identity comes from the authenticated API key. There is no owner parameter.

```bash
curl "http://localhost:8000/trust?domain=techcrunch.com"

curl "http://localhost:8000/trust/report?days=30&limit=10"

curl -X POST http://localhost:8000/trust/override \
  -H "Content-Type: application/json" \
  -d '{"domain":"example.com","score":0.3,"reason":"known low quality"}'

curl -X DELETE "http://localhost:8000/trust/override?domain=example.com"
```

`GET /trust` without `domain` returns the distribution, the top domains and
graph counts. `GET /trust/graph?domain=...&kind=contradicts` returns only one
edge type.

## How `web_query` uses it

`web_query` reads trust when a query contains a trust predicate:

```sql
SELECT facts, sources FROM web
WHERE topic = 'Indian startup funding Q4 2026'
  AND trust > 0.8
```

After a successful query, the executor feeds the surviving facts into the graph
unless `web_query.record_trust` is false:

```yaml
web_query:
  record_trust: true
```

Recording is best-effort. A failed trust write is logged and never turns a
successful query into a failed one. Set `record_trust: false` on a read-only
deployment.

## Configuration

| Setting | Default | Meaning |
|---------|---------|---------|
| `memory.trust.prior_alpha` | `2.0` | Beta prior successes |
| `memory.trust.prior_beta` | `2.0` | Beta prior failures |
| `web_query.record_trust` | `true` | Feed query evidence into the graph |

With the default empty `memory.database_path`, the REST API, the CLI and
`web_query` all use the same `jiro.db`. If you point memory at a separate file,
`/trust` and `jiro trust` read that file while `web_query` records into the
database the server opened — set `web_query.record_trust: false` there, or keep
one database, if you want a single graph.

## Data model

Three additive tables, created by the normal schema on `connect()`:

- `memory_domain_trust` — the Beta posterior and the four EWMA signals
- `trust_edges` — `(source, target, kind, topic)` with observation counts
- `trust_overrides` — manual score, reason and timestamps

`POST /memory/forget` deletes all three tables for the owner.

## Limitations

- Comparison is lexical, not semantic. It catches rephrasing and numeric
  disagreement, not subtle contradiction.
- A domain's score reflects the queries it appeared in. It is not a global
  reputation imported from elsewhere.
- The 95% interval uses the normal approximation to the Beta posterior. It is
  honest about small samples but conservative near 0 and 1.
- No source data leaves the machine; trust is computed offline from search
  results Jiro already has.
