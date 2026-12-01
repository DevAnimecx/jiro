"""Model Context Protocol server package.

The protocol engine lives in :mod:`jiro.mcp.server`; the HTTP transports live
in :mod:`jiro.mcp.transport`. 2026-07-28 is the default protocol; older
revisions remain available for clients that still send ``initialize``.
"""

from __future__ import annotations

from .server import (
    CAPABILITIES,
    HANDOFF_ROLES,
    JiroMCPServer,
    MCPError,
    PROTOCOL_VERSION,
    ProgressReporter,
    SERVER_VERSION,
    SUPPORTED_PROTOCOL_VERSIONS,
    build_handoff_brief,
    run_mcp_stdio,
)
from .protocol import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
)

__all__ = [
    "CAPABILITIES",
    "HANDOFF_ROLES",
    "INTERNAL_ERROR",
    "INVALID_PARAMS",
    "INVALID_REQUEST",
    "JiroMCPServer",
    "MCPError",
    "METHOD_NOT_FOUND",
    "PARSE_ERROR",
    "PROTOCOL_VERSION",
    "ProgressReporter",
    "SERVER_VERSION",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "build_handoff_brief",
    "run_mcp_stdio",
]

# Register the extensions this build implements. Registration lives here so a
# plain ``import jiro.mcp`` advertises a complete ``server/discover`` result,
# even before ``JiroMCPServer.start()`` runs.
from . import apps_extension as _apps_extension  # noqa: E402
from . import events_extension as _events_extension  # noqa: E402
from . import skills_extension as _skills_extension  # noqa: E402
from . import tasks_extension as _tasks_extension  # noqa: E402

_tasks_extension.register()
_events_extension.register()
_skills_extension.register()
_apps_extension.register()
