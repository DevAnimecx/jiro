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

from jiro.a2a.delegate import (
    A2AClient,
    choose_tool,
    delegate_task,
    execute_local,
    extract_engines,
    extract_sources,
    extract_trust,
    unwrap_tool_result,
)
from jiro.a2a.discovery import (
    Peer,
    PeerRegistry,
    discover_mdns,
    mdns_available,
    normalise_url,
    probe,
    url_from_service,
)
from jiro.a2a.protocol import (
    CARD_PATH,
    PROTOCOL,
    TASKS_PATH,
    A2AError,
    A2ARoleError,
    A2AValidationError,
    AgentCard,
    Provenance,
    TaskRequest,
    TaskResult,
)
from jiro.a2a.roles import (
    DEFAULT_ROLES,
    ROLES,
    Role,
    normalise_role,
    normalise_roles,
    tools_for,
)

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
