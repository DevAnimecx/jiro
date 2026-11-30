# Examples

Runnable, dependency-light scripts that use Jiro's public HTTP API.

| Script | What it does |
|---|---|
| [`aeo_visibility.py`](aeo_visibility.py) | Measures brand mentions and owned-domain results across engines |

## AEO visibility sweep

Start Jiro first:

```bash
jiro serve
```

Then:

```bash
python examples/aeo_visibility.py "acme analytics" \
  --domains acme.com --engines google,bing,brave
```

Add `--json` for machine-readable output. Point at a secured server with
`--endpoint http://host:8000 --api-key "$JIRO_API_KEY"`.

The output counts brand mentions in titles and snippets, owned-domain results,
and a simple share of voice. It is a starting point: adjust `--brand` for
aliases and run the same query set on a schedule to track movement.
