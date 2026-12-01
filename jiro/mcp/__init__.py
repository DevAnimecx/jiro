"""Model Context Protocol server package.

The protocol engine lives in :mod:`jiro.mcp.server`; the HTTP transports live
in :mod:`jiro.mcp.transport`. 2026-07-28 is the default protocol; older
revisions remain available for clients that still send ``initialize``.
"""

from __future__ import annotations

from .server import (
    CAPABILITIES,
    HANDOFF_ROLES,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    MCPError,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    PROTOCOL_VERSION,
    SERVER_VERSION,
    SUPPORTED_PROTOCOL_VERSIONS,
    JiroMCPServer,
    ProgressReporter,
    build_handoff_brief,
    run_mcp_stdio,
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
