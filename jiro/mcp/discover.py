"""``server/discover`` response builder.

Discovery is the only optional pre-flight call in 2026-07-28. It returns the
server identity, supported protocol versions and capabilities — not the tool
catalog. Tools stay on ``tools/list`` so the two can be cached independently.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, Mapping, Optional

from .extensions import supported_extensions
from .protocol import (
    CAPABILITIES,
    DISCOVERY_TTL_MS,
    PROTOCOL_VERSION,
    SERVER_VERSION,
    SUPPORTED_PROTOCOL_VERSIONS,
)


def build_discover_result(
    *,
    capabilities: Optional[Mapping[str, Any]] = None,
    instructions: str = "",
) -> Dict[str, Any]:
    caps = deepcopy(dict(capabilities or CAPABILITIES))
    extensions = supported_extensions()
    if extensions:
        caps.setdefault("extensions", {}).update(extensions)
    else:
        caps.setdefault("extensions", {})

    result: Dict[str, Any] = {
        "protocolVersion": PROTOCOL_VERSION,
        "supportedVersions": list(SUPPORTED_PROTOCOL_VERSIONS),
        "serverInfo": {"name": "jiro", "version": SERVER_VERSION},
        "capabilities": caps,
        "ttlMs": DISCOVERY_TTL_MS,
        "cacheScope": "public",
        "resultType": "complete",
    }
    if instructions:
        result["instructions"] = instructions
    return result
