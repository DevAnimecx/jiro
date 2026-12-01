# Live web monitoring

Jiro can watch a URL, a search topic or a social platform query and tell you
when it changes. Watches are durable SQLite rules, checked by an in-process
scheduler, and delivered through the MCP events stream, a webhook or the log.
There is no external cron, no queue and no cloud dependency.

```bash
jiro watch add --url https://competitor.com/pricing --interval 1h --diff
jiro watch add --topic "OpenAI pricing" --interval 6h
jiro watch add --social --platform reddit --query "jirosearch" --alert webhook:https://hooks.example/j
jiro watch list
jiro watch history <id> --last 7d
```

## What a rule is

| Field | Values | Notes |
|---|---|---|
| `kind` | `url`, `topic`, `social` | A URL is fetched directly; topic and social rules run a search. |
| `target` | URL or query | Social queries are scoped to the platform's domain. |
| `interval_seconds` | `60s`, `5m`, `1h`, `7d` | Clamped to `watch.min_interval_seconds` / `max_interval_seconds`. |
| `condition` | `changed`, `contains:TEXT`, `not_contains:TEXT` | Applied to the newly observed text. |
| `alert` | `mcp`, `log`, `none`, `webhook:https://...` | `mcp` needs no configuration: the event is written to SQLite. |
| `diff_mode` | `text`, `semantic` | Semantic similarity is opt-in and falls back to token Jaccard. |

Rules are owner-scoped. The CLI uses the anonymous namespace unless
`JIRO_WATCH_OWNER` names an API key; the HTTP/MCP server uses the authenticated
key. A caller cannot see or edit another owner's rules.

## The check loop

```text
next_check_at due
      |
      v
atomic claim (move next_check_at forward)
      |
      v
fetch page or run search  -> normalise text -> SHA-256
      |
      +-- first check ------> baseline   (no alert)
      +-- same hash --------> unchanged  (no alert)
      +-- new hash ---------> diff -> condition -> watch.changed event
      +-- fetch error ------> watch.error event, last good snapshot kept
```

The scheduler is an `asyncio` task started by `jiro serve` and by the MCP
server. `watch.tick_seconds` (default 10) bounds how long after a due check the
alert is published; the rule's own interval decides when the page is read.
`jiro watch check <id>` runs a check immediately, which is useful for a first
baseline and for tests.

A claim is a single conditional `UPDATE ... WHERE next_check_at <= now`, so two
processes sharing one database cannot check the same rule twice. An error keeps
the last good hash and snapshot: a transient 503 does not make the next
successful read look like a change from nothing.

## CLI

```bash
jiro watch add --url https://example.com/pricing --diff
jiro watch add --topic "OpenAI pricing" --interval 1h --condition contains:enterprise
jiro watch add --social --platform reddit --query "jirosearch" --alert webhook:https://...
jiro watch list [--all]
jiro watch pause <id>
jiro watch resume <id>
jiro watch check <id>
jiro watch history <id> --last 30d
jiro watch remove <id>
jiro watch run [--once]
```

`jiro watch run` is for installs that do not run `jiro serve`: it runs the same
scheduler in the foreground. `--once` checks everything currently due and exits,
which is convenient from a system timer if you prefer one.

## MCP events

Watch alerts are published on the existing stateless events extension:

- `events/list` advertises `watch.changed` and `watch.error` in addition to the
  task lifecycle events, and lists them under `watchEventTypes`.
- `events/poll` and `events/stream` merge task events and watch events for the
  authenticated owner, ordered by timestamp.
- `events/subscribe` accepts the watch types.
- A `taskId` filter returns task events only; watch alerts are owner-wide.

Each watch event has the same cursor shape as a task event:

```json
{
  "eventId": "watch:42",
  "taskId": null,
  "ruleId": "wat_...",
  "type": "watch.changed",
  "ts": 1790000000.0,
  "cursor": "1790000000.000000",
  "metadata": {
    "rule_id": "wat_...",
    "kind": "url",
    "target": "https://example.com/pricing",
    "check_id": "wch_...",
    "status": "changed",
    "summary": "1 words added, 1 removed: - $10 / + $12",
    "added_words": 1,
    "removed_words": 1,
    "diff": "--- before\n+++ after\n..."
  }
}
```

Pass the previous `cursor` as `after` to poll incrementally. `events/stream`
holds the request open for up to 30 seconds, so a subscribed client receives the
alert without polling on a timer of its own.

## Diffing

The default path is deterministic and offline: HTML is reduced to text,
whitespace is normalised, words are compared and a bounded unified diff is
stored with the check. A one-word change is detected and counted.

`diff_mode: semantic` (or `watch.semantic: true`) adds a similarity score. If
`onnxruntime` and a local model are installed (`pip install
'jirosearch[semantic]'`), `JIRO_WATCH_ONNX_MODEL` points at the model and the
score comes from embeddings. Otherwise the score is a token Jaccard estimate.
The import is lazy, so the base install and the Docker image stay small.

## Storage

Three additive tables, created by the normal schema bootstrap:

| Table | Purpose |
|---|---|
| `watch_rules` | Durable subscription, schedule and last good snapshot. |
| `watch_checks` | One row per check: status, diff, word counts, HTTP status, similarity. |
| `watch_events` | Append-only MCP event stream, polled by cursor. |

History is pruned to `watch.history_days` (30 by default) by the same scheduler
tick. Removing a rule deletes its checks and events.

## Configuration

```yaml
watch:
  enabled: true
  tick_seconds: 10
  min_interval_seconds: 60
  max_interval_seconds: 2592000
  max_concurrent_checks: 2
  request_timeout_seconds: 30
  max_snapshot_chars: 200000
  history_days: 30
  max_rules: 200
  semantic: false
  webhook_timeout_seconds: 10
```

A malformed `watch:` section disables the subsystem and logs an error; search
keeps serving. `enabled: false` skips the scheduler entirely.

## Alert delivery

- `mcp` (default) writes a `watch_events` row. Any events client for the same
  owner sees it.
- `log` writes the same row and emits a structured log line.
- `webhook:https://...` POSTs `{type, rule, check, event}` with a bounded
  timeout. A webhook failure is logged and never fails the check.
- `none` records the check and suppresses the alert.

A baseline is stored in `watch_checks` without an alert; the first alert is the
first real change.
