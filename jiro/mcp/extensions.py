"""MCP extension registry.

The 2026-07-28 revision makes extensions first-class: a server advertises the
ones it implements in ``server/discover`` and a client opts in per request via
``_meta.io.modelcontextprotocol/clientCapabilities.extensions``.

Handlers register here as they are implemented. Until then an extension is not
advertised, because claiming support for a method the server does not answer is
worse than omitting it.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, Mapping

TASKS = "io.modelcontextprotocol/tasks"
EVENTS = "io.modelcontextprotocol/events"
SKILLS = "io.modelcontextprotocol/skills"
APPS = "io.modelcontextprotocol/ui"
EMA = "io.modelcontextprotocol/enterprise-managed-authorization"

ALL_EXTENSIONS = (TASKS, EVENTS, SKILLS, APPS, EMA)

#: Extension method -> extension identifier. Used to gate calls on the
#: capabilities the client declared in ``params._meta``.
EXTENSION_METHODS: Dict[str, str] = {
    "tasks/get": TASKS,
    "tasks/update": TASKS,
    "tasks/cancel": TASKS,
    "events/list": EVENTS,
    "events/poll": EVENTS,
    "events/stream": EVENTS,
    "events/subscribe": EVENTS,
    "skills/list": SKILLS,
    "skills/get": SKILLS,
}


_IMPLEMENTED: Dict[str, Dict[str, Any]] = {}


def register(name: str, settings: Mapping[str, Any] | None = None) -> None:
    """Advertise an extension and its settings object."""
    if name not in ALL_EXTENSIONS:
        raise ValueError(f"unknown MCP extension: {name}")
    _IMPLEMENTED[name] = dict(settings or {})


def unregister(name: str) -> None:
    _IMPLEMENTED.pop(name, None)


def supported_extensions() -> Dict[str, Dict[str, Any]]:
    """Return a copy of the advertised extension map."""
    return {name: dict(settings) for name, settings in _IMPLEMENTED.items()}


def client_extensions(client_capabilities: Mapping[str, Any] | None) -> set[str]:
    """Return the extension identifiers a client declared for this request."""
    if not client_capabilities:
        return set()
    extensions = client_capabilities.get("extensions")
    if not isinstance(extensions, Mapping):
        return set()
    return {str(name) for name in extensions}


def supports(name: str) -> bool:
    return name in _IMPLEMENTED


def implemented() -> Iterable[str]:
    return tuple(_IMPLEMENTED)


def declared_extensions(meta: Mapping[str, Any] | None) -> set[str] | None:
    """Extensions the client explicitly declared for this request.

    Returns ``None`` when the request carries no client capability map, which
    means "unspecified" (a legacy stdio client) rather than "supports none".
    An explicit map with no ``extensions`` key returns an empty set.
    """
    if not isinstance(meta, Mapping):
        return None
    capabilities = meta.get("io.modelcontextprotocol/clientCapabilities")
    if not isinstance(capabilities, Mapping):
        return None
    return client_extensions(capabilities)
