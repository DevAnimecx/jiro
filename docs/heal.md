# Self-healing scrapers

A site changes its HTML and Jiro repairs the scraper itself: it notices that a
selector no longer matches, derives new selectors from the page, tests the
candidate against several pages, and hot-patches the schema. If the candidate
does not pass, the previous schema stays active and the attempt is flagged for
review. Nothing is applied silently.

There is no cloud service and no extra database: schemas, patches and sample
pages live in the same SQLite file, and the repair works offline. When a BYOK
or local Ollama model is configured it proposes the selectors; otherwise a
deterministic class/id/tag heuristic does.

```bash
jiro heal --all                 # repair every scraper that has samples
jiro heal --scraper brave       # one scraper
jiro heal --scraper brave --dry-run
jiro heal --history             # previous attempts
jiro logs --heal                # patches with before/after diffs
```

## What a schema is

A schema is data, not code: a container selector plus one selector per field.

```json
{
  "name": "brave",
  "version": 3,
  "container": "div.snippet",
  "fields": {
    "title": {"selector": "div.title a", "attr": "text", "many": false, "required": true},
    "link": {"selector": "div.title a", "attr": "href", "many": false, "required": true},
    "snippet": {"selector": "div.snippet-description", "attr": "text", "many": false, "required": true}
  }
}
```

`attr` is `text` (default), `href`, `src`, `content` or any HTML attribute.
`many: true` collects every match into a list. `required: false` fields do not
block a repair when they are empty.

## The repair loop

```text
scrape cycle
    |
    v
detect: selector missing | 403/CAPTCHA | layout shift | schema mismatch
    |
    v
capture the page as a sample (rolling window per scraper)
    |
    v
repair: BYOK/Ollama JSON -> heuristic fallback
    |
    v
validate against the newest >= min_samples pages
    |
    +-- >= min_pass_rate --> hot-patch schema, version += 1, log the diff
    |
    +-- below threshold ---> keep previous schema, record fallback, review=1
```

Detection runs on every observed page. Blocked responses (401/403/407/429) and
upstream 5xx errors are reported but marked **not healable**: a selector rewrite
cannot fix a CAPTCHA or a dead origin. Those still fall back with a warning.

## What gets stored

Three additive tables, created by the normal schema on connect:

| Table | Contents |
|---|---|
| `heal_schemas` | One row per scraper: current version, schema JSON, review flag. |
| `heal_patches` | Append-only attempts: `applied` or `fallback`, with before/after JSON and a unified diff. Dry runs are not persisted. |
| `heal_samples` | Rolling HTML samples used for validation (`max_samples` per scraper). |

The previous schema is never overwritten by a failed candidate. A fallback
patch keeps both schemas and the validation failures, so `jiro logs --heal`
answers "what broke, what was tried, and why was it rejected".

## Validation rules

- At least `min_samples` pages (default 3) must be available. Each page passes
  only when it yields at least one record with every required field populated.
- A candidate is accepted at `pass_rate >= min_pass_rate` (default 0.8).
- `jiro heal --dry-run` runs detection, repair and validation, prints the
  candidate, and changes nothing.

Because every scrape cycle captures its page, a site-wide layout change heals
once enough pages from the new layout have been seen. Until then the scraper
keeps the previous schema, records a fallback, and flags the attempt for
review.

## Wiring a scraper

The manager is transport-free. Wrap any fetch that returns HTML:

```python
from jiro.heal import HealableExtractor, HealManager

extractor = HealableExtractor(schema, fetch_html, healer=manager)
records = await extractor.scrape("https://example.com/search?q=jiro")
```

`scrape` captures the page, observes it, and — when a repair is accepted —
re-extracts with the new schema in the same cycle. `schema` is updated in
place, so the next call uses the patched selectors.

For a lower-level integration call `manager.observe(scraper, html, url=...,
error=..., status_code=...)` directly. It returns a `HealOutcome` with
`status` (`healthy`, `applied`, `dry_run`, `fallback`, `skipped`), the failure
kind, the patch and the validation report.

## Configuration

```yaml
heal:
  enabled: true
  min_pass_rate: 0.8
  min_samples: 3
  max_samples: 20
  max_dom_chars: 20000
  use_llm: true
```

`min_pass_rate` is clamped to `0.5`-`1.0`, `min_samples` to `1`-`10`,
`max_samples` to `min_samples`-`100`, and `max_dom_chars` to
`2,000`-`200,000`. Setting `use_llm: false` keeps the deterministic repair and
never constructs a model client.

## Limits

- Healing targets CSS-selector scrapers. JSON API scrapers (Reddit, Hacker
  News) do not use selectors and are reported as having no schema.
- A repair only rewrites selectors. It cannot fix pagination, authentication or
  a changed response format.
- Validation samples are HTML in SQLite; keep `max_samples` modest on small
  disks.
- `heal_schemas` is per database. Two processes sharing one file see the same
  current schema.
