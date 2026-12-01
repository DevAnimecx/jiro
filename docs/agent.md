# `jiro agent` - One Command Research

One command. One question. A comparison table, a cited answer, and a saved
report.

```bash
jiro agent "Research the top 5 competitors to JiroSearch. For each: pricing, features, GitHub stars, last update. Output as a comparison table. Cite all sources."
```

No account, no API key required. Without a model, Jiro uses deterministic
extraction and an extractive answer. With a model (BYOK or local Ollama), it also
chooses entities and writes the prose answer.

## What happens

| Stage | What it does | Works offline |
|-------|--------------|:---:|
| Recall | Look for the same question in episodic memory; return the saved report when the artifact still exists | Yes |
| Discover | Search the question once and read the result titles | Yes |
| Plan | Parse `For each: ...` into columns, choose up to N real entities | Yes |
| Search | One search per entity, fan-out in parallel | Yes |
| Fetch | Read the top pages in full; fall back to the snippet when a page fails | Yes |
| Extract | Quote the sentence that answers each attribute, per source | Yes |
| Validate | Group agreeing values, apply trust, flag disagreeing sources | Yes |
| Synthesise | Cited prose answer, or an extractive summary | Yes |
| Save | Write `jiro_research/<slug>.md` and `<slug>.json` | Yes |
| Remember | Episode + one semantic fact per filled cell | Yes |
| Trust | Move posteriors only for cells two independent domains agree on | Yes |

Every citation is a page the run actually fetched or read as a snippet. The
model never supplies a URL.

## Output

```text
Jiro agent
──────────────────────────────────────────────────────────────────────
Across 8 cited sources, 2 entities were compared:
Acme — pricing: Acme pricing starts at $20 per month. [1][2]
Acme — GitHub stars: Acme has 1,200 GitHub stars. [1][2]

 Entity  pricing                          features
 Acme    Acme pricing starts at $20 ...    Acme features include ... [1][2]
 Beta    Beta pricing is free for ...      Beta features cover ... [1][2]

Sources
  [1] Acme pricing and features
      https://alpha-one.test/acme
  [2] Acme review
      https://alpha-two.test/acme

2 entities · 8 cited sources · 3.41s
Saved markdown: C:\work\jiro_research\research-the-top-2-...-6f9ce692.md
Saved json:     C:\work\jiro_research\research-the-top-2-...-6f9ce692.json
Memory episode: mem_...
Trust updated: alpha-one.test, alpha-two.test, beta-one.test, beta-two.test
```

The JSON file is the durable artifact:

```json
{
  "schema_version": 1,
  "question": "...",
  "answer": "... [1][2] ...",
  "entities": ["Acme", "Beta"],
  "attributes": ["pricing", "features"],
  "rows": [
    {"entity": "Acme", "cells": {
      "pricing": {"value": "...", "confidence": 0.71, "sources": [1, 2],
                   "domains": ["alpha-one.test", "alpha-two.test"],
                   "contested": false}
    }}
  ],
  "sources": [{"id": 1, "url": "https://...", "domain": "...", "trust": 0.5}],
  "trust_updated": ["alpha-one.test"],
  "artifacts": {"json": "...", "markdown": "..."}
}
```

`confidence` combines source agreement and trust. It is not a probability that
the claim is true.

## Caching

The episode stores the event, the answer summary and a reference to the saved
JSON. Running the same question again reads that artifact and returns it with
`cached: true` in well under a second, without searching.

```bash
jiro agent "same question"        # cached
jiro agent --fresh "same question" # run again, overwrite the artifact
```

Deleting the artifact invalidates the cache; the next run searches again. Old
episodes expire with `memory.episodic_retention_days` (90 days by default).

## Flags

| Flag | Default | Purpose |
|------|---------|---------|
| `-n, --entities` | 5 | Maximum entities to compare (1-10) |
| `-s, --sources` | 4 | Search results kept per entity |
| `-f, --fetch` | 2 | Pages read in full per entity |
| `-o, --out` | `./jiro_research` | Report directory |
| `-e, --engine` | `auto` | Engine, or `auto` for fallback |
| `--json` | off | Print the report as JSON instead of the table |
| `--no-memory` | off | Do not read or write memory |
| `--no-trust` | off | Do not read or update trust |
| `--no-llm` | off | Force deterministic extraction and synthesis |
| `--fresh` | off | Ignore the cached answer |
| `-c, --config` | `~/.jiro/config.yaml` | Config file |

## Models

No key is required. To use a model:

```bash
jiro ai setup --provider openai --api-key "$OPENAI_API_KEY" --model gpt-4o-mini
```

or a local one:

```bash
ollama pull llama3.1
jiro ai setup --provider ollama --model llama3.1
```

The model is used for two jobs only:

1. Choose entity names from titles that already appeared in the results.
2. Extract or summarise cells with source ids supplied in the prompt.

Every model-proposed cell needs a valid source id from the current run, or it is
dropped. `--no-llm` proves the rest of the pipeline still works.

## Ownership

Memory and trust are scoped by `owner_key_id`. The CLI uses the anonymous/system
namespace by default. Set `JIRO_AGENT_OWNER` (or `JIRO_THREAD_OWNER`) to write
into an authenticated key's namespace.

## Limits

- Extraction is extractive. If no sentence mentions the attribute, the cell is
  empty rather than guessed.
- Entities come from result titles (or quotes in the question). A question that
  names neither and has no model may fail with `no entities could be identified`.
- One search per entity. Raise `--sources` for more evidence, `--entities` for a
  wider table.
- Trust moves only when two independent domains corroborate the same value; a
  single-source cell cannot raise or lower a domain's posterior.
- There is no REST endpoint for this pipeline. For a long-running, steerable run
  use `jiro thread` or the `research_thread` MCP tool; for one-shot research in
  a script, use the JSON file.
