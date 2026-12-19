# Code Mode

Code Mode is the interaction model where the agent writes a short program
against a handful of function stubs instead of receiving every tool schema up
front. Jiro ships 29 MCP tools; pasting 29 JSON schemas into a prompt is waste.
Code Mode turns them into `jiro.search(...)`, `jiro.scrape(...)`,
`jiro.web_query(...)` and one function per remaining tool that the agent calls
from code.

Jiro does not need a new server for this. The stubs call the same MCP endpoint
([MCP 2026-07-28](mcp.md)) through a narrow bridge, so a Code Mode agent sees
exactly the same tools as every other MCP client.

## Step 1 - install and start Jiro

```bash
pip install jirosearch==0.6.3
jiro serve
```

Nothing else is required for a local run. If you enabled auth, create a key and
export it; the bridge reads `JIRO_API_KEY` and sends it as `X-API-Key`:

```bash
export JIRO_API_KEY="jsk_..."      # PowerShell: $env:JIRO_API_KEY = "jsk_..."
```

Check the server before wiring an agent:

```bash
curl http://127.0.0.1:8000/health
```

## Step 2 - generate the stubs and point the client at them

The manifest is generated from the live tool schemas, so it cannot drift from
the API:

```bash
python - <<'PY'
from jiro.codemode import build_manifest

manifest = build_manifest()
open("jiro_tools.py", "w").write(manifest.python_stub())
open("jiro_tools.js", "w").write(manifest.javascript_stub())
print(manifest.prompt())
PY
```

On PowerShell, save that snippet to `stubs.py` and run `python stubs.py`.
`manifest.prompt()` is the compact list to paste into the agent's system prompt;
`jiro_tools.py` and `jiro_tools.js` are the function bodies.

Then give the client two instructions:

1. "Use the functions in `jiro_tools.py`. Every call goes through the injected
   `jiro` object."
2. "Run the code in Jiro's sandbox; do not open sockets or files yourself."

| Client | Where the instructions go |
|--------|---------------------------|
| Claude Code | `CLAUDE.md`, plus the stub file in the project root. Keep the MCP server configured as a fallback: `claude mcp add jiro -- jiro mcp` |
| OpenCode | `AGENTS.md`, plus the stub file. The MCP entry stays in `opencode.jsonc` for non-Code-Mode sessions |
| Codex | `AGENTS.md` (or the task prompt), plus the stub file. The MCP entry stays in the Codex config for tool-mode sessions |

The three clients differ in how they load context, not in the tool surface.
Anything that can read a file and run Python or JavaScript can use the stubs.
If a client only supports JSON tool schemas, keep using the MCP server directly;
nothing here replaces it.

To see every signature without writing a file:

```bash
python -c "from jiro.codemode import build_manifest; print(build_manifest().python_stub())"
```

## Step 3 - write code and run it

The host injects one object. In a trusted local session you can build it around
a bridge yourself:

```python
from jiro.codemode import Bridge, BridgePolicy, ToolFacade, run_code

bridge = Bridge(
    "http://127.0.0.1:8000/mcp",
    policy=BridgePolicy(
        allowed_tools=frozenset({"search", "scrape", "web_query"}),
        max_calls=8,
        timeout=30.0,
    ),
)

code = '''
results = jiro.search("Indian startup funding Q4 2026", num=5)
page = jiro.scrape(results["organic_results"][0]["link"], format="markdown")
facts = jiro.web_query(
    "SELECT facts, sources FROM web "
    "WHERE topic = 'Indian startup funding Q4 2026' "
    "AND freshness < 7d AND trust > 0.6 LIMIT 10"
)
result = {
    "titles": [item["title"] for item in results["organic_results"]],
    "page_chars": len(page.get("content", "")),
    "facts": facts["facts"],
}
'''

outcome = run_code(code, tools=ToolFacade(bridge))
print(outcome.stdout)
print(outcome.calls)        # ('search', 'scrape', 'web_query')
print(outcome.value)        # JSON-safe dict
```

`run_code` returns the value of a single expression, or the value assigned to
`result` in a block, plus captured `stdout`, the tool names called, the step
count and elapsed milliseconds.

The agent usually never writes that wrapper. It writes the code in the middle;
the host builds the bridge and calls `run_code`.

## What the sandbox allows

`SandboxPolicy` defaults are deliberately small:

| Limit | Default | Effect |
|-------|---------|--------|
| `max_steps` | 200,000 | Raises `SandboxTimeout` after that many executed lines |
| `max_seconds` | 20 | Watchdog for a blocked or C-level loop |
| `max_output_chars` | 20,000 | `print` output is truncated |
| `max_value_chars` | 200,000 | Returned value is truncated |
| `allowed_tools` | `search`, `scrape`, `web_query` | Everything else is refused |

The code cannot import modules, call `open`, `eval`, `exec`, `compile`,
`getattr`, `setattr` or `globals`, touch a dunder attribute such as
`().__class__`, or use a `global` statement. The only capability it receives is
the injected `jiro` object, and every call on that object goes through
`BridgePolicy`: tool allowlist, call budget, request/response byte caps, timeout
and a loopback-only URL by default.

This is a language-level sandbox, not a kernel sandbox. It stops accidental and
casual escapes; it is not a promise about hostile native code. When the code is
adversarial, run Jiro itself in a container or microVM (gVisor, Firecracker) and
give the sandbox only the loopback bridge. The bridge never accepts redirects,
so a 302 cannot move a call off loopback either.

## Why not just MCP?

Use both. MCP is how an agent discovers a few tools at the start of a session.
Code Mode is how it composes them without spending the context window on 25
schemas. The bridge speaks MCP, so the two paths share one authorization model,
one rate limiter and one implementation of each tool.

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| `bridge host 'host' is not loopback` | URL is not local | Use `127.0.0.1`, or set `allow_remote=True` deliberately |
| `bridge request failed: [WinError 10061]` | Server is not running | `jiro serve` |
| `tool 'scrape' is not allowed` | Policy allowlist | Add the tool to `BridgePolicy.allowed_tools` |
| `call budget exhausted` | Too many calls in one run | Raise `max_calls` or split the task |
| `step budget exhausted` | Runaway loop | Fix the loop; raise `max_steps` only for real work |
| `401` from the bridge | Auth enabled, no key | Export `JIRO_API_KEY` or pass `api_key=` |
