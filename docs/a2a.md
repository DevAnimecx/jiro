# Agent-to-Agent Delegation

Jiro instances can delegate work to each other. One instance keeps the user
session and the answer; another instance does the scraping, the social search or
the compliance check, and returns the result with provenance.

No broker. No cloud directory. A SQLite peer registry works on localhost, and
mDNS is an optional LAN convenience.

## Roles, not free-form tools

A role is a fixed subset of Jiro's 26 MCP tools:

| Role | Tools |
|------|-------|
| `researcher` | `search`, `get_context`, `scrape`, `search_graph`, `web_query` |
| `social` | `social_search`, `social_scrape`, `social_batch` |
| `compliance` | `web_query`, `search`, `search_graph`, `get_context` |
| `monitoring` | `monitor_status`, `health_check`, `cache_stats`, `task_status` |

The receiving instance enforces the role allowlist itself. A caller cannot talk
its way into a tool the role does not include.

## Step 1 - start two instances

```bash
jiro serve --port 8000
jiro serve --port 8001        # second terminal
```

Give each one a name and a role list in `~/.jiro/config.yaml`:

```yaml
a2a:
  instance: social-box
  roles: [social, monitoring]
server:
  public_url: http://127.0.0.1:8001
```

The default advertises all four roles.

## Step 2 - register the peer

```bash
jiro network add http://127.0.0.1:8001 --role social --name social-box
jiro network list
```

`add` fetches `/.well-known/agent-card.json` and refuses a role the peer does
not advertise. With `--no-probe` it registers the URL without a card and marks
it unhealthy until the first successful call.

If both machines have the optional `zeroconf` package:

```bash
pip install zeroconf
jiro network discover --save
```

mDNS advertises `_jiro._tcp.local.`; discovery stores what it finds in the same
registry, so `jiro network list` is the one place to look.

## Step 3 - delegate

```bash
# A researcher asking a social peer for sentiment
jiro network delegate http://127.0.0.1:8001 \
  "what are people saying about Jiro" --role social

# A structured query, executed by the peer
jiro network delegate http://127.0.0.1:8001 \
  "funding Q4" --sql "SELECT facts, sources FROM web WHERE topic = 'Indian startup funding Q4 2026' LIMIT 5"
```

From Python:

```python
import asyncio
from jiro.a2a import A2AClient, TaskRequest

async def main():
    client = A2AClient()
    result = await client.delegate(
        "http://127.0.0.1:8001",
        TaskRequest(
            task="what are people saying about Jiro",
            role="social",
            payload={"query": "Jiro search"},
        ),
    )
    print(result.provenance.instance)   # social-box
    print(result.provenance.sources)    # pages the peer actually read
    print(result.result)

asyncio.run(main())
```

A task can name a tool explicitly with `payload={"tool": "web_query",
"arguments": {"sql": "..."}}`. The tool still has to be inside the role.

## Provenance

Every result carries:

```json
{
  "instance": "social-box",
  "url": "http://127.0.0.1:8001",
  "role": "social",
  "tools": ["social_search"],
  "engines": ["twitter", "reddit"],
  "sources": ["https://..."],
  "trust": {"example.com": 0.91},
  "elapsed_ms": 412
}
```

The client refuses a result whose provenance URL does not match the peer it
called, so a peer cannot attribute its answer to a third party. Delegation is
depth-limited to two hops so two instances cannot ping-pong a task.

## REST

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/.well-known/agent-card.json` | Agent card |
| `GET` | `/v1/a2a/card` | Agent card, versioned path |
| `POST` | `/v1/a2a/tasks` | Run a delegated task |
| `GET` | `/v1/a2a/tasks` | Recent delegated tasks |

When `auth.enabled` is true, peers authenticate like any other client: send
`X-API-Key` or a bearer token. When auth is off, the endpoint is open on the
interface you bound; keep it on loopback or a trusted LAN.

## Limits

- No cross-instance memory: a peer returns a result, it does not read the
  caller's memory.
- No recursive fan-out beyond two hops.
- Task history is stored in `a2a_tasks` in the same SQLite file. It contains the
  result and provenance; it is not a queue.
- mDNS is discovery only. If multicast is blocked, use `jiro network add`.
