# Compliance & Responsible Use

Jiro is a **web scraping and search tool**. Because it issues real HTTP requests
to third-party sites, operators must comply with those sites' Terms of Service,
`robots.txt`, and applicable law (including GDPR/CCPA). Jiro ships a **compliance
layer** to help — but compliance remains the operator's responsibility.

## robots.txt

When `scraping.robots_txt.enabled` is `true` (default), Jiro checks
`robots.txt` before each search. In non-strict mode it logs a warning and
continues; in `strict_mode: true` it refuses disallowed paths. Crawl-delay is
respected between requests.

```yaml
scraping:
  robots_txt:
    enabled: true
    strict_mode: false
    user_agent: "JiroBot/1.0 (+https://github.com/DevAnimecx/jiro)"
    cache_ttl_seconds: 3600
```

## Terms-of-Service acknowledgments

`ComplianceManager` tracks ToS acceptance per engine and user. Records are
persisted to the `tos_acknowledgments` SQLite table and expose:

- `POST /compliance/acknowledge` — record acceptance (IP, UA, version)
- `GET /compliance/acknowledged?engine=...` — check acceptance (in-memory + DB)
- `GET /compliance/report` — full compliance report (admin)

## Audit logging

`AuditMiddleware` logs method, path, status and latency. The `ComplianceLogger`
records search events (engine, query, cached, results count) without storing
query parameters, request bodies or API keys — no PII/secret leakage.

## GDPR / CCPA notes

- **Data minimization**: queries are not logged by default (`privacy.log_queries:
  false`).
- **Right to erasure**: the SQLite DB can be cleared with `jiro db` tooling or by
  deleting `~/.jiro/jiro.db`.
- **Data residency**: because Jiro is self-hosted, all data stays in your
  infrastructure.

## Provenance ledger (0.6.3 Receipts)

Every verified ask, verify, collection ingest and collection search appends to
`retrieval_ledger`, an append-only hash-chained SQLite table. SQLite triggers
refuse `UPDATE` and `DELETE`. Entries carry retrieval metadata, packet hashes,
URLs and snapshot hashes — not full page text.

- `GET /provenance/summary`, `/provenance/ledger`, `/provenance/verify`.
- `GET /provenance/export?format=jsonl|a12`: hash-chained JSONL or an
  Article 12-oriented JSON projection.
- `GET /provenance/audit-pack` and `jiro audit pack`: a zip with a SHA-256
  manifest, ledger export, verification report, methodology, redacted config,
  evidence packets and referenced snapshots. `jiro audit verify pack.zip`
  checks it offline.
- Collection hits are labeled `private`; collection packets keep hashed
  snapshots of local document text alongside web receipts.

Audit packs and exports **support record-keeping and review; they are not a
legal certification or a guarantee of source accuracy**.

## Best practices

1. Set a descriptive `user_agent` identifying your project.
2. Enable `strict_mode` for conservative crawling.
3. Use BYOK residential proxies and respect rate limits.
4. Keep `tos_acknowledgments` for audit trails.
5. Register only the folders you intend to index via `collections.roots`, and
   keep `jiro audit verify` / `jiro audit pack` in your retention workflow.
