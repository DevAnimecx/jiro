"""Protocol constants for the MCP 2026-07-28 stateless revision.

Kept separate from :mod:`jiro.mcp.server` so discovery helpers and extension
modules can import the version and capability shape without import cycles.
"""

from __future__ import annotations

from jiro import __version__

#: Newest revision this server speaks. 2026-07-28 removes the handshake and
#: protocol-level sessions; every request is self-describing.
PROTOCOL_VERSION = "2026-07-28"

#: Revisions accepted on the legacy ``initialize`` path. 2025-11-25 is
#: transport-compatible with 2025-03-26 for the primitives Jiro exposes.
SUPPORTED_PROTOCOL_VERSIONS = [
    "2026-07-28",
    "2025-11-25",
    "2025-03-26",
    "2024-11-05",
]

SERVER_VERSION = __version__

# JSON-RPC error codes used by MCP.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

RESULT_TYPE_COMPLETE = "complete"

#: Cached discovery metadata. Tools and resources change on deploy, not per
#: request, so a five-minute TTL is safe and keeps prompt caches stable.
DISCOVERY_TTL_MS = 300_000
LIST_TTL_MS = 60_000

CAPABILITIES = {
    "tools": {"listChanged": True},
    "resources": {"subscribe": False, "listChanged": False},
    "prompts": {"listChanged": False},
    # Filled by jiro.mcp.extensions.supported_extensions().
    "extensions": {},
}
