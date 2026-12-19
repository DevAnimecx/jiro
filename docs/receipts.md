# Receipts, Collections and the Workbench

Jiro 0.6.3 ("Receipts") adds verified answers, private local collections, an
offline-first Workbench, a hash-chained provenance ledger and easier
distribution. Everything below runs on your hardware in the same single
SQLite file and the same Python process.

## Verified answers

`POST /ask` (or `jiro ask "..." --verified`) searches, reads pages, and returns a
`jiro.receipts/v1` **evidence packet**. Unlike a plain answer, every supported
claim points at a quote that appears verbatim in a hashed snapshot of fetched
page text or private collection content.

```bash
jiro ask "When was Python first released?" --verified
jiro ask "When was Python first released?" --verified --json
jiro ask "What is our launch codename?" --scope collection
jiro ask "compare our docs with the web" --scope both --collection-id col_...
```

```json
{
  "id": "pkt_...",
  "schema": "jiro.receipts/v1",
  "query": "When was Python first released?",
  "scope": "web",
  "status": "verified",
  "answer": "Python was first released in 1991 [1].",
  "claims": [
    {
      "id": "clm_...",
      "text": "Python was first released in 1991.",
      "status": "verified",
      "flags": [],
      "receipt": {
        "id": "rcpt_...",
        "url": "https://example.com/python",
        "title": "Python",
        "source_label": "web",
        "source_type": "web",
        "quote": "It was first released in 1991.",
        "quote_start": 48,
        "quote_end": 77,
        "snapshot_hash": "b3f1...",
        "fetched": true,
        "fetched_at": 1790000000.0,
        "disagreements": []
      }
    }
  ],
  "counts": {"claims": 1, "verified": 1, "partial": 0, "unsupported": 0},
  "engine_requested": "google",
  "engine_served": "brave",
  "packet_hash": "9c02...",
  "ledger_seq": 12
}
```

### Statuses and flags

| Status | Meaning |
|--------|---------|
| `verified` | Every claim matched an exact quote in fetched content with no cross-source conflict. |
| `partial` | At least one claim is snippet-only (`snippet_only`) or conflicts with another source (`conflict:numeric`, `conflict:negation`). |
| `contradicted` | Sources disagree and the packet records the disagreement. |
| `insufficient_evidence` | Nothing supports the answer, so Jiro refuses. |

Claim statuses are `verified`, `partial` or `unsupported`. An unsupported claim
keeps its reason in `flags` (for example `no_supporting_quote`).

### Refusals

A refusal is a first-class `insufficient_evidence` packet with a
`refusal: {type, reason, message}` object and an answer that starts with
`Insufficient evidence`. Refusals are still sealed, stored and recorded in the
provenance ledger.

| Reason | When |
|--------|------|
| `no_sources` | Retrieval returned no sources. |
| `no_collection_sources` | Collection scope matched nothing. |
| `web_retrieval_failed` | Web retrieval failed before producing sources. |
| `no_claims` | The answer had no checkable claims. |
| `no_supported_claims` | Every claim was unsupported. |
| `no_supporting_quote` | A quote could not be located in the snapshot. |

### Verify

`jiro verify` (or `POST /verify`) works offline against stored snapshots:

```bash
jiro verify "Python was created by Guido van Rossum." --scope web
jiro verify --packet pkt_abc123
jiro verify --packet pkt_abc123 --claim-id clm_def456
jiro verify --pack audit.zip
```

Free claims are checked against web/collection sources; stored packets are
re-verified claim by claim (packet hash, snapshot hash and quote span). Exit
code is `0` when the target is supported and intact, `1` otherwise.

## Private Collections

Collections are local-only indexes stored in SQLite with FTS5 and BM25 ranking.
Hits are always labeled `private`.

### Register allowed roots

Jiro refuses files outside operator-registered roots — there is no arbitrary
file access.

```yaml
collections:
  enabled: true
  roots:
    - C:/Users/me/notes          # alias: notes
    - /srv/team-docs             # alias: team-docs
  max_file_bytes: 2000000
```

Or set `JIRO_COLLECTION_ROOTS` to a comma/`;`-separated list of directories.
Each root is addressable as `root://<alias>/<relative-path>` as well as by
absolute path. Traversal and paths outside a root return
`collection_access_denied` (HTTP 403).

### Supported inputs

- Text-like files: `.txt`, `.md`, `.markdown`, `.html`, `.htm`, `.json`,
  `.jsonl`, `.csv`, `.log`. HTML is reduced to readable text; JSON is flattened
  into text for search.
- Inline text (`--text`, stdin `-`, or `{"text": ...}`).
- URLs (`--url` or `{"url": ...}`), fetched with the shared scraper (SSRF and
  robots.txt checks apply).

Re-ingesting identical content returns `status: "unchanged"` instead of adding a
duplicate; changed content updates the document in place. Documents are chunked
with character offsets (`chunk_chars: 900`, `chunk_overlap: 150`) and content
SHA-256 hashes are stored.

```bash
jiro collections create "Notes" -d "team notes"
jiro collections ingest col_abc123 root://notes/launch.md
jiro collections ingest col_abc123 --text "The codename is Marigold." --title "Memo"
jiro collections search "codename"
jiro collections docs col_abc123
jiro collections doc col_abc123 doc_...
jiro collections remove-doc col_abc123 doc_... --yes
jiro collections delete col_abc123 --yes
jiro collections roots --json
```

Search accepts an optional `--collection` restriction. If FTS5 is unavailable
Jiro falls back to a `LIKE` query, and queries with only punctuation return an
empty result instead of an error.

### HTTP routes

| Method | Path | Purpose |
|--------|------|---------|
| `POST` | `/ask` | Verified answer packet (`query`, optional `scope`, `collection_ids`, `max_sources`) |
| `POST` | `/verify` | Verify a claim, packet, or claim in a packet |
| `GET` | `/receipts` | List recent packets |
| `GET` | `/receipts/{packet_id}` | Fetch one packet |
| `POST` | `/receipts/{packet_id}/verify` | Re-verify a packet |
| `GET` | `/receipts/{packet_id}/bundle` | Evidence bundle zip (ledger + this packet + referenced snapshots) |
| `GET` | `/provenance/summary` | Ledger summary and chain status |
| `GET` | `/provenance/ledger` | Ledger entries |
| `GET` | `/provenance/verify` | Verify the hash chain |
| `GET` | `/provenance/export?format=jsonl\|a12` | Export ledger |
| `GET` | `/provenance/audit-pack` | Full audit pack zip |
| `GET` | `/collections` | List collections |
| `GET` | `/collections/roots` | Registered roots and aliases |
| `POST` | `/collections` | Create a collection |
| `GET/DELETE` | `/collections/{collection_id}` | Get or delete a collection |
| `GET/POST` | `/collections/{collection_id}/documents` | List or ingest documents |
| `GET/DELETE` | `/collections/{collection_id}/documents/{document_id}` | Get or delete one document |
| `POST` | `/collections/search` | Search collections (BM25) |

When auth is enabled, collections and packets are scoped to the owning API key;
other keys receive `404` rather than a divergent "forbidden" signal.

## Workbench

```bash
jiro up                    # prints the Workbench URL and starts the server
jiro up --open             # also opens http://127.0.0.1:8000/workbench
```

`/workbench` is a single self-contained page served by the same process:

- Ask (verified answers with receipts)
- Search (web search results)
- Collections (create, ingest text, search, inspect documents)
- Provenance & Audit (ledger chain status, exports, audit pack, verify)
- Engine health

It uses only same-origin `/workbench/static/app.css` and
`/workbench/static/app.js`, under a strict `Content-Security-Policy:
default-src 'self'`. There is no CDN, no inline script or style, no Node build
and no external network requirement to render.

## Provenance ledger and audit packs

Every ask, verify, ingest and collection search is appended to
`retrieval_ledger`, an append-only hash-chained SQLite table. SQLite triggers
refuse `UPDATE` and `DELETE`, and each entry includes `prev_hash` and
`entry_hash`. The ledger stores retrieval metadata, packet IDs, URLs, packet
hashes and snapshot hashes — not full page text.

```bash
jiro audit verify                         # verify the local hash chain
jiro audit export --format jsonl          # hash-chained JSONL
jiro audit export --format a12            # Article 12-oriented JSON projection
jiro audit pack --out audit.zip           # full pack
jiro audit pack --packet pkt_abc --out bundle.zip
jiro audit verify audit.zip               # offline verification
```

Audit pack contents: `manifest.json` (SHA-256 of every file), `ledger.jsonl`,
`ledger_a12.json`, `verification_report.json`, `methodology.md`, `version.json`,
`config.redacted.json` (secrets removed), `packets/*.json` and the referenced
`snapshots/*.json`. `verify_audit_pack` checks the manifest, rejects unlisted
files, verifies the ledger chain and head, re-checks every packet hash and
confirms referenced snapshots exist.

> Audit packs support record-keeping and review. They are not a legal
> certification or a guarantee of source accuracy.

## MCP tools and profiles

MCP gains three tools: `ask`, `verify` and `collections` (actions: `list`,
`create`, `ingest_text`, `ingest_file`, `ingest_url`, `search`, `documents`,
`delete_document`, `delete`). The `dashboard` tool also surfaces receipts and
provenance counts.

```bash
jiro mcp --profile minimal          # stdio server with only verified-answer tools
jiro connect --profile minimal      # write --profile minimal into client configs
```

| Profile | Tools |
|---------|-------|
| `full` (default) | All 29 tools |
| `minimal` | `search`, `get_context`, `scrape`, `ask`, `verify`, `collections` |

In the minimal profile, `tools/list` returns only those six tools and a call to
any other tool fails with JSON-RPC `-32602` (`INVALID_PARAMS`), including the
available tool list in `error.data`. Set `JIRO_MCP_PROFILE=minimal` as an
alternative to the flag.

## Google CSE migration

Google's Custom Search JSON API shuts down on 2027-01-01. Jiro can scan a
project for CSE usage and translate existing query strings:

```bash
jiro migrate mapping
jiro migrate cse --path . --params "q=ai+act&cx=abc&num=5&start=1"
jiro migrate cse --path . --json
```

The scan flags `googleapis.com/customsearch`, `cse.google.com`, `cx=`, API-key
environment names and SDK imports. The parameter translation maps `q`, `num`,
`start` (1-based to 0-based), `safe`, `hl`, `gl` → `location`,
`lr` → `language`, `siteSearch` → `include_domains`/`exclude_domains`,
`searchType` → `type` and `dateRestrict` → `time_range`, and reports deviations
for non-portable parameters (`cx`, `key`, `sort`, `filetype`, `exactTerms`, …).
The generated request targets Jiro's SerpAPI-compatible `/search.json`
endpoint.

## Configuration

```yaml
collections:
  enabled: true
  roots: []                  # operator-registered directories
  max_file_bytes: 2000000
  chunk_chars: 900
  chunk_overlap: 150
  max_search_results: 20

receipts:
  enabled: true
  default_scope: web         # web | collection | both
  ledger_retention: indefinite
  max_claims: 60
```

Environment overrides follow the nested naming convention, for example
`JIRO_COLLECTIONS__ROOTS` or `JIRO_COLLECTION_ROOTS` for roots, and
`JIRO_RECEIPTS__DEFAULT_SCOPE`.

## Scope and limits

- Verification is deterministic and offline. It checks exact token overlap and
  quote spans; it does not do semantic entailment or machine-learned NLI.
- Conflict detection covers simple numeric and negation disagreements, and only
  downgrades claims when a related source overlaps the claim.
- Collections ingest text-like files only in 0.6.3. PDF parsing, embeddings and
  vector search are not part of this release.
- There is no hosted service, account, billing tier or external database. Data
  stays in your SQLite file.
