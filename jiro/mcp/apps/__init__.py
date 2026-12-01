"""MCP Apps dashboard (T12).

The dashboard is one tool and one HTML resource. The tool returns the panel in
hosts that render ``text/html;profile=mcp-app``; every button in the panel is
another call to the same tool, so reads and mutations share one code path, one
owner namespace and one audit trail.
"""

from .actions import ACTIONS, handle_action
from .dashboard import (
    DASHBOARD_URI,
    MIME_TYPE,
    cache_stats,
    dashboard_html,
    engines,
    snapshot,
    template,
    threads,
    trust,
)

__all__ = [
    "ACTIONS",
    "DASHBOARD_URI",
    "MIME_TYPE",
    "cache_stats",
    "dashboard_html",
    "engines",
    "handle_action",
    "snapshot",
    "template",
    "threads",
    "trust",
]
