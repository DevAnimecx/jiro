"""MCP Apps extension (``io.modelcontextprotocol/ui``).

Apps are HTML resources addressed with ``ui://`` and served with the
``text/html;profile=mcp-app`` media type. Jiro ships one small search console
that calls the same tools over the host bridge; there is no template manifest
and no server-side app runtime.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from . import extensions
from .protocol import INVALID_PARAMS

_EXTENSION_ID = extensions.APPS
_MIME = "text/html;profile=mcp-app"

_SEARCH_APP = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Jiro Search</title>
<style>
  :root { color-scheme: light dark; }
  body { font: 14px/1.5 system-ui, sans-serif; margin: 0; padding: 16px; }
  form { display: flex; gap: 8px; }
  input { flex: 1; padding: 8px; }
  button { padding: 8px 14px; }
  ol { padding-left: 20px; }
  li { margin: 8px 0; }
</style>
</head>
<body>
<h1>Jiro Search</h1>
<form id="search">
  <input id="q" name="q" placeholder="Search the web" autocomplete="off" required>
  <button type="submit">Search</button>
</form>
<ol id="results"></ol>
<script>
  const form = document.getElementById('search');
  const results = document.getElementById('results');
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    results.replaceChildren();
    const query = document.getElementById('q').value.trim();
    if (!query) return;
    const response = await window.mcp.request({
      method: 'tools/call',
      params: { name: 'search', arguments: { query } }
    });
    const items = response?.result?.structuredContent?.results || [];
    for (const item of items) {
      const li = document.createElement('li');
      const link = document.createElement('a');
      link.href = item.url;
      link.textContent = item.title || item.url;
      li.append(link);
      results.append(li);
    }
  });
</script>
</body>
</html>
"""

_APPS: Dict[str, Dict[str, str]] = {
    "search": {
        "uri": "ui://jiro/search.html",
        "description": "Search the web and list result links.",
        "html": _SEARCH_APP,
    },
    "dashboard": {
        "uri": "ui://jiro/dashboard.html",
        "description": "Engine health, research threads, cache and trust scores.",
        "html": "",
    },
}


def _dashboard_html() -> str:
    from .apps import dashboard_html

    return dashboard_html()


_APPS["dashboard"]["html"] = _dashboard_html()


def register() -> None:
    extensions.register(_EXTENSION_ID, {
        "mimeType": _MIME,
        "resources": [app["uri"] for app in _APPS.values()],
    })


def app_resources() -> List[Dict[str, Any]]:
    return [
        {
            "uri": app["uri"],
            "name": f"Jiro {name} app",
            "description": app["description"],
            "mimeType": _MIME,
        }
        for name, app in sorted(_APPS.items())
    ]


def read_app(uri: str) -> Optional[Dict[str, Any]]:
    if not uri.startswith("ui://"):
        return None
    for app in _APPS.values():
        if app["uri"] == uri:
            return {"contents": [{
                "uri": uri,
                "mimeType": _MIME,
                "text": app["html"],
            }]}
    return None


def _invalid(message: str, **data: Any):
    from .server import MCPError

    return MCPError(INVALID_PARAMS, message, data=data or None)


async def handle(server: Any, method: str, params: Mapping[str, Any]) -> Dict[str, Any]:
    raise _invalid(f"unsupported apps method: {method}")
