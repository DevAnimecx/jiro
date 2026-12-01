"""Routing and capability gating for MCP extension methods.

Extension modules are imported lazily so :mod:`jiro.mcp.server` can import the
dispatcher from inside its dispatch loop without a circular import at module
load time.
"""

from __future__ import annotations

from typing import Any, Dict, Mapping

from . import extensions
from .protocol import METHOD_NOT_FOUND


def _handler_for(extension_id: str):
    from . import apps_extension, events_extension, skills_extension, tasks_extension

    return {
        extensions.TASKS: tasks_extension.handle,
        extensions.EVENTS: events_extension.handle,
        extensions.SKILLS: skills_extension.handle,
        extensions.APPS: apps_extension.handle,
    }[extension_id]


async def handle_extension(server: Any, method: str,
                           params: Mapping[str, Any]) -> Dict[str, Any]:
    from .server import MCPError

    extension_id = extensions.EXTENSION_METHODS.get(method)
    if extension_id is None:
        raise MCPError(METHOD_NOT_FOUND, f"method not found: {method}")
    if not extensions.supports(extension_id):
        raise MCPError(METHOD_NOT_FOUND, f"method not found: {method}",
                       data={"extension": extension_id})

    declared = extensions.declared_extensions(params.get("_meta"))
    if declared is not None and extension_id not in declared:
        raise MCPError(
            METHOD_NOT_FOUND,
            f"client did not declare extension {extension_id}",
            data={"extension": extension_id,
                  "declared": sorted(declared)},
        )

    handler = _handler_for(extension_id)
    return await handler(server, method, params)
