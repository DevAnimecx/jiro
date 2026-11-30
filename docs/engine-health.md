# Engine health and the canary

Nine engines is a liability if you cannot tell which ones are working. Jiro
tracks every engine attempt and probes them on a schedule, so "the API is up"
never hides "Google has been serving CAPTCHAs for twenty minutes".

## What gets recorded

Every attempt through the orchestrator records one outcome per engine:

| Path | Recorded |
|------|----------|
| `GET /search` (sequential fallback) | success, block, engine error, irrelevant results |
| `search.race_engines: true` | each racer, independently |
| Canary probe | one real query per engine |
| `GET /health/engines?probe=true` | one real query per engine |

A result that parses but shares no terms with the query counts as a failure.
That is the bot-wall signature: HTTP 200, a page of unrelated links.

## The breaker

Five consecutive failures (configurable) mark an engine **open**. An open
engine is moved to the back of the fallback order, never removed:

```
before: google, bing, brave        after: bing, brave, google
```

If every engine is open they are all still attempted. Refusing to search
because the breaker says so would be worse than a slow request. An engine
requested by name keeps its place at the head for the same reason — the caller
asked for it.

Cooldown is 300 seconds. A single success closes the breaker immediately; it
does not wait out the cooldown.

## The canary

One real query per configured engine every 15 minutes, in-process, started and
stopped with the server. No external scheduler, no metrics account.

It refreshes the picture on an idle instance and logs breaker transitions, so
an engine that breaks at 03:00 shows up in the log at 03:15 rather than when
the first user hits it.

## Reading it

`GET /health` includes observed state for every configured engine, plus the
canary's last run. It never issues an upstream request, so it stays cheap
enough for a container probe.

```json
{
  "status": "ok",
  "database": "ok",
  "engines": {
    "google": {
      "state": "open",
      "success_rate": 0.06,
      "samples": 50,
      "consecutive_failures": 12,
      "cooldown_remaining_s": 211.4,
      "last_error_code": "engine_blocked"
    },
    "bing": { "state": "closed", "success_rate": 0.94, "samples": 50 }
  },
  "canary": { "enabled": true, "runs": 12, "last_healthy": 8, "last_total": 9 }
}
```

`GET /health/engines` returns the same data with one entry per engine.
`?probe=true` forces an immediate real search per engine — useful when
debugging, too slow for a liveness loop.

`GET /engines` and the MCP `list_engines` tool include the same `health` block.

Overall `status` is `ok` while at least one engine can answer, `degraded` when
every engine's breaker is open or a dependency check fails. An individual
blocked engine is shown, not escalated: it is what fallback is for.

## Configuration

```yaml
health:
  canary:
    enabled: true
    interval_seconds: 900
    timeout_seconds: 15
    initial_delay_seconds: 60
    query: "jiro"
  circuit_breaker:
    failure_threshold: 5
    cooldown_seconds: 300
    window: 50
```

Environment overrides follow the usual pattern:

```bash
JIRO_HEALTH__CANARY__ENABLED=false
JIRO_HEALTH__CIRCUIT_BREAKER__FAILURE_THRESHOLD=10
```

Turn the canary off on a metered connection or when every request already goes
through the instance: real traffic keeps the tracker warm without the
synthetic queries.
