"""Agent-to-agent delegation (T11).

Jiro instances can discover each other on localhost or a LAN, hand each other a
task in a named role, and receive the answer with provenance attached. There is
no broker and no cloud directory: a SQLite peer registry always works, and mDNS
is an optional convenience.

* :mod:`jiro.a2a.protocol` - card, task and result envelopes
* :mod:`jiro.a2a.roles` - role -> tool allowlists
* :mod:`jiro.a2a.discovery` - SQLite registry, card probe, optional mDNS
* :mod:`jiro.a2a.delegate` - outbound client and local execution
* :mod:`jiro.a2a.api` - card and task endpoints
* :mod:`jiro.a2a.cli` - ``jiro network ...``
"""

from jiro._lazy import lazy_exports

_DELEGATE = "jiro.a2a.delegate"
_DISCOVERY = "jiro.a2a.discovery"
_PROTOCOL = "jiro.a2a.protocol"
_ROLES = "jiro.a2a.roles"

lazy_exports(globals(), {
    "A2AClient": _DELEGATE,
    "choose_tool": _DELEGATE,
    "delegate_task": _DELEGATE,
    "execute_local": _DELEGATE,
    "extract_engines": _DELEGATE,
    "extract_sources": _DELEGATE,
    "extract_trust": _DELEGATE,
    "unwrap_tool_result": _DELEGATE,
    "Peer": _DISCOVERY,
    "PeerRegistry": _DISCOVERY,
    "discover_mdns": _DISCOVERY,
    "mdns_available": _DISCOVERY,
    "normalise_url": _DISCOVERY,
    "probe": _DISCOVERY,
    "url_from_service": _DISCOVERY,
    "CARD_PATH": _PROTOCOL,
    "PROTOCOL": _PROTOCOL,
    "TASKS_PATH": _PROTOCOL,
    "A2AError": _PROTOCOL,
    "A2ARoleError": _PROTOCOL,
    "A2AValidationError": _PROTOCOL,
    "AgentCard": _PROTOCOL,
    "Provenance": _PROTOCOL,
    "TaskRequest": _PROTOCOL,
    "TaskResult": _PROTOCOL,
    "DEFAULT_ROLES": _ROLES,
    "ROLES": _ROLES,
    "Role": _ROLES,
    "normalise_role": _ROLES,
    "normalise_roles": _ROLES,
    "tools_for": _ROLES,
})

__all__ = [
    "A2AClient",
    "A2AError",
    "A2ARoleError",
    "A2AValidationError",
    "AgentCard",
    "CARD_PATH",
    "DEFAULT_ROLES",
    "PROTOCOL",
    "Peer",
    "PeerRegistry",
    "Provenance",
    "ROLES",
    "Role",
    "TASKS_PATH",
    "TaskRequest",
    "TaskResult",
    "choose_tool",
    "delegate_task",
    "discover_mdns",
    "execute_local",
    "extract_engines",
    "extract_sources",
    "extract_trust",
    "mdns_available",
    "normalise_role",
    "normalise_roles",
    "normalise_url",
    "probe",
    "tools_for",
    "unwrap_tool_result",
    "url_from_service",
]
