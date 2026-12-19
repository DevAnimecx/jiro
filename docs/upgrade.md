# Upgrade to 0.6.3

0.6.3 is additive for data, configuration and the wire protocol. Existing
0.6.0 and 0.6.1 databases open in place; startup creates the new receipts,
provenance and collections tables without touching existing rows.

```bash
sqlite3 ~/.jiro/jiro.db ".backup '$HOME/jiro-backup-$(date +%F).db'"
pip install --upgrade jirosearch==0.6.3
jiro --version          # jiro v0.6.3
jiro serve
```

New surfaces in 0.6.3: `jiro ask "..." --verified`, `jiro verify`,
`jiro collections ...`, `jiro audit ...`, `/workbench`, and three new MCP tools
(`ask`, `verify`, `collections`). `jiro connect --profile minimal` limits MCP
clients to the six verified-answer tools. See [receipts.md](receipts.md) and
[RELEASE_NOTES.md](../RELEASE_NOTES.md).

## Upgrading from 0.6.0 or 0.5.x (0.6.1 changes)

The 0.6.1 release was breaking for a few configuration and protocol
assumptions. If you are still on 0.6.0 or 0.5.x, read the notes below before
you upgrade a box you care about. Upgrading straight to 0.6.3 applies the same
additive migrations.

## 1. Back up the database

```bash
sqlite3 ~/.jiro/jiro.db ".backup '$HOME/jiro-backup-$(date +%F).db'"
```

`.backup` is safe while the server is running. `cp` is not. Also copy
`jiro_research/` if you want saved reports to survive a restore.

## 2. Upgrade

```bash
pip install --upgrade jirosearch==0.6.3
jiro --version          # jiro v0.6.3
jiro serve              # additive migrations run on startup
```

Migrations only add tables and columns. Nothing is dropped, and no backfill is
required. The new tables cover memory, trust edges, threads, watches, heal
patches, A2A peers and the benchmark cache.

## 3. Configuration changes

| Setting | 0.5.x | 0.6.x | Action |
|---------|-------|-------|--------|
| `cache.type` | `sqlite`, `memory`, `redis` | `sqlite`, `memory` | Change `redis` to `sqlite` |
| `cache.path` | Separate cache file | Removed | Delete the key; cache lives in `db.path` |
| `cache.url` | Redis URL | Removed | Delete the key |
| `db.path` | SQLite file | SQLite file | Unchanged |
| `auth.enabled` | Default off | Default off | Unchanged |
| `scraping.proxy.*` | `url`, `provider` | adds `list_file`, `failure_threshold`, `cooldown_seconds`, `health_check` | Optional |

If `cache.type` is still `redis`, the server ignores the value and uses SQLite;
remove the key so the config matches what runs.

Environment variables that no longer do anything: `JIRO_CACHE__URL`,
`JIRO_CACHE__PATH`. Remove them from your unit file or compose file.

## 4. MCP clients

The default protocol is now `2026-07-28` (stateless). What changes for a client:

- No `initialize` / `initialized` handshake on the default path.
- No `Mcp-Session-Id` header.
- Every request carries `MCP-Protocol-Version` and
  `params._meta.io.modelcontextprotocol/protocolVersion`, and they must agree.
- `Mcp-Method` must match the JSON-RPC method; `tools/call` also needs
  `Mcp-Name`.
- `server/discover` is the capability endpoint.

Clients that only speak `2025-11-25`, `2025-03-26` or `2024-11-05` still
negotiate a session; nothing needs to change for them. A client that sends
neither a version nor `_meta` is rejected rather than guessed at.

```bash
jiro connect            # rewrites configs with backup
jiro connect --list
jiro setup --uninstall --client cursor   # rollback one client
```

## What is new after the upgrade

Nothing is enabled that changes existing responses. New surfaces are opt-in:

```bash
jiro agent "compare sqlite and postgres for a small app"   # new
jiro memory stats                                          # new
jiro thread "How do vector DBs compare?"                   # new
jiro watch add https://example.com --every 1h              # new
jiro trust --report                                        # new
jiro bench --limit 5                                       # new
```

Existing `/search`, `/scrape`, `/context` and `/v1/graph/*` payloads keep their
shape. `/search` gains `engine_requested`, `engine_substituted` and
`skipped_engines` in `search_metadata`, which are additive.

## Docker

```bash
docker compose down
docker compose pull        # or: docker build -t jirosearch:0.6.3 .
docker compose up -d
```

The volume is unchanged. The 0.6 image is Alpine, non-root (uid 10001) and has
no browser. If you relied on Playwright inside the image, build a derived image
with the `browser` extra; the default image no longer includes it.

Check that the data directory is writable by uid 10001:

```bash
docker run --rm -v jiro-data:/data alpine chown -R 10001:10001 /data
```

## Rollback

```bash
pip install jirosearch==0.5.1
cp ~/jiro-backup-2026-12-02.db ~/.jiro/jiro.db
jiro serve
```

0.5.1 ignores the new tables, so a database that has been run on 0.6 still opens
on 0.5.1. Restoring the backup is the safer path if you wrote a lot of memory.

## Checklist

1. Back up `jiro.db`.
2. Remove `cache.type: redis`, `cache.url` and `cache.path`.
3. Upgrade and start; confirm `jiro --version` and `GET /health`.
4. Re-run `jiro connect` for MCP clients that speak the new protocol.
5. Run `jiro bench --limit 5` to confirm the engine path works.
6. Read `RELEASE_NOTES.md` for the full list of 15 changes.
