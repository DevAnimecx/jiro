"""Deprecated import path for the MCP HTTP transport.

The transport moved to :mod:`jiro.mcp.transport` when MCP became a package.
This module stays so existing imports and third-party integrations keep
working through 0.6.x.
"""

from __future__ import annotations

from jiro.mcp.transport import *  # noqa: F401,F403
