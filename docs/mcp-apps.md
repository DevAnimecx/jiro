# MCP Apps Dashboard

Jiro ships an interactive panel for hosts that implement MCP Apps
(`io.modelcontextprotocol/ui`). It is one tool and one HTML resource: engine
health, the last three research threads, cache statistics and the top five trust
scores. Buttons in the panel are tool calls, not a second API.

## Step 1 - connect a host that renders apps

Claude, VS Code, ChatGPT and other MCP Apps hosts load `ui://` resources. Add
Jiro exactly as you would for any MCP session:

```bash
jiro mcp --transport http        # or: jiro serve
```

```json
{
  "mcpServers": {
    "jiro": {"command": "jiro", "args": ["mcp"]}
  }
}
```

The capability is advertised by the host, not configured in Jiro. A host that
does not render apps still gets the same data as JSON from the tool call.

## Step 2 - open the dashboard

Ask the agent to run the `dashboard` tool, or call it directly:

```json
{"method": "tools/call", "params": {"name": "dashboard", "arguments": {}}}
```

The result contains a text summary and a `resource` block:

```json
{
  "uri": "ui://jiro/dashboard.html",
  "mimeType": "text/html;profile=mcp-app",
  "text": "<!doctype html> ..."
}
```

The panel refreshes itself by calling `dashboard` with `action: "data"`.

## Step 3 - use the panel

| Section | What it shows |
|---------|---------------|
| Engines up | 9 engine indicators; green means the engine instantiated, red means it did not |
| Active threads | The three most recent research threads, their status and question |
| Cache hit rate | Hits, misses, requests and the ratio for this process |
| Top trust scores | Five domains with a 95% interval from the trust graph |

| Button | What it calls |
|--------|---------------|
| Refresh | `dashboard` `action=data` |
| Kill thread | `dashboard` `action=kill_thread`, `thread_id=...` |
| Add watch | `dashboard` `action=add_watch`, `url=...` (kind inferred) |
| Run benchmark | `dashboard` `action=run_benchmark` (no network; engine instantiation latency) |

Every button goes through `tools/call` on the same server, in the same `mcp`
owner namespace as a direct tool call. Each mutation is appended to the audit
chain as an `mcp_app` event with the action, target and result.

## Security

- No network: the HTML has no external scripts, styles, fonts or images, and the
  template declares `permissions.network: false`.
- No storage and no navigation.
- The panel cannot call arbitrary tools. It calls `dashboard` only; the server
  decides which actions exist.
- The template is reviewable at `jiro/mcp/apps/template.json`.

## Limits

- Threads and watches are scoped to the MCP owner (`mcp`). A thread created over
  REST with a different key is not visible in the panel.
- "Run benchmark" is a status benchmark, not the full query benchmark. Use
  `jiro bench` for 100-query latency and accuracy numbers.
- Engine health is an instantiation check by default so opening the panel does
  not fan out nine live searches. Call `health_check` with `live=true` for
  reachability.
