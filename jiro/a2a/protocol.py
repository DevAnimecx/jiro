"""Agent-to-agent protocol types.

A2A in Jiro is deliberately small: one agent card per instance, one task
envelope, one result envelope with provenance. There is no orchestration
service and no broker - an instance discovers a peer, posts a task to it, and
receives a result that says which instance, role, tools and sources produced
it.

The shapes are JSON-first so they can cross a process boundary unchanged. The
protocol string is versioned separately from the package version, because a
0.6.1 bugfix must not invalidate a running mesh.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

PROTOCOL = "jiro-a2a/1"
CARD_PATH = "/.well-known/agent-card.json"
TASKS_PATH = "/v1/a2a/tasks"


class A2AError(RuntimeError):
    """Base class for delegation failures."""


class A2AValidationError(A2AError):
    """A card, task or result failed validation."""


class A2ARoleError(A2AError):
    """The role is unknown or the tool is outside the role's allowlist."""


def new_id(prefix: str = "task") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _text(value: Any, name: str, *, limit: int = 4000, required: bool = True) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise A2AValidationError(f"{name} is required")
    if len(text) > limit:
        raise A2AValidationError(f"{name} is longer than {limit} characters")
    return text


def _tuple(value: Any, *, limit: int = 64) -> Tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple, set, frozenset)):
        raise A2AValidationError("expected a list of strings")
    items = [str(item).strip() for item in value if str(item).strip()]
    return tuple(items[:limit])


@dataclass(frozen=True)
class AgentCard:
    """What a peer publishes about itself."""

    name: str
    url: str
    version: str
    roles: Tuple[str, ...]
    tools: Tuple[str, ...] = ()
    description: str = ""
    protocol: str = PROTOCOL
    instance: str = ""
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "protocol": self.protocol,
            "name": self.name,
            "description": self.description,
            "url": self.url.rstrip("/"),
            "version": self.version,
            "instance": self.instance or self.name,
            "roles": list(self.roles),
            "tools": list(self.tools),
            "capabilities": {"delegation": True, "provenance": True},
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AgentCard":
        if not isinstance(payload, Mapping):
            raise A2AValidationError("agent card must be an object")
        protocol = str(payload.get("protocol") or PROTOCOL)
        if protocol != PROTOCOL:
            raise A2AValidationError(
                f"unsupported protocol {protocol!r}; expected {PROTOCOL!r}")
        url = _text(payload.get("url"), "url", limit=2000)
        if not url.startswith(("http://", "https://")):
            raise A2AValidationError("agent card url must be http or https")
        roles = _tuple(payload.get("roles"))
        if not roles:
            raise A2AValidationError("agent card must declare at least one role")
        return cls(
            name=_text(payload.get("name"), "name", limit=200),
            url=url,
            version=_text(payload.get("version"), "version", limit=100),
            roles=roles,
            tools=_tuple(payload.get("tools")),
            description=str(payload.get("description") or "")[:2000],
            protocol=protocol,
            instance=str(payload.get("instance") or "")[:200],
            updated_at=float(payload.get("updated_at") or time.time()),
        )


@dataclass(frozen=True)
class TaskRequest:
    """A unit of work one Jiro instance asks another to perform."""

    task: str
    role: str = "researcher"
    payload: Dict[str, Any] = field(default_factory=dict)
    parent_id: str = ""
    requester: str = ""
    deadline_ms: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task": self.task,
            "role": self.role,
            "payload": dict(self.payload),
            "parent_id": self.parent_id,
            "requester": self.requester,
            "deadline_ms": self.deadline_ms,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "TaskRequest":
        if not isinstance(payload, Mapping):
            raise A2AValidationError("task request must be an object")
        candidate = payload.get("payload") or {}
        if not isinstance(candidate, Mapping):
            raise A2AValidationError("payload must be an object")
        return cls(
            task=_text(payload.get("task"), "task"),
            role=str(payload.get("role") or "researcher")[:100],
            payload=dict(candidate),
            parent_id=str(payload.get("parent_id") or "")[:100],
            requester=str(payload.get("requester") or "")[:300],
            deadline_ms=int(payload.get("deadline_ms") or 0),
        )


@dataclass(frozen=True)
class Provenance:
    """Where a delegated result came from.

    Every field is filled by the instance that ran the task. A caller can store
    the envelope next to its own answer and answer "which Jiro, which role,
    which engine, which pages, what trust" without asking anyone.
    """

    instance: str
    url: str
    role: str
    tools: Tuple[str, ...] = ()
    engines: Tuple[str, ...] = ()
    sources: Tuple[str, ...] = ()
    trust: Dict[str, float] = field(default_factory=dict)
    elapsed_ms: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "instance": self.instance,
            "url": self.url.rstrip("/"),
            "role": self.role,
            "tools": list(self.tools),
            "engines": list(self.engines),
            "sources": list(self.sources),
            "trust": dict(self.trust),
            "elapsed_ms": self.elapsed_ms,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "Provenance":
        if not isinstance(payload, Mapping):
            raise A2AValidationError("provenance must be an object")
        trust_raw = payload.get("trust") or {}
        trust: Dict[str, float] = {}
        if isinstance(trust_raw, Mapping):
            for key, value in list(trust_raw.items())[:100]:
                try:
                    trust[str(key)] = float(value)
                except (TypeError, ValueError):
                    continue
        return cls(
            instance=_text(payload.get("instance"), "provenance.instance", limit=200),
            url=_text(payload.get("url"), "provenance.url", limit=2000),
            role=_text(payload.get("role"), "provenance.role", limit=100),
            tools=_tuple(payload.get("tools")),
            engines=_tuple(payload.get("engines")),
            sources=_tuple(payload.get("sources"), limit=500),
            trust=trust,
            elapsed_ms=int(payload.get("elapsed_ms") or 0),
        )


@dataclass(frozen=True)
class TaskResult:
    """A delegated result plus its provenance."""

    task_id: str
    status: str
    role: str
    result: Any = None
    provenance: Optional[Provenance] = None
    error: str = ""
    created_at: float = field(default_factory=time.time)

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "status": self.status,
            "role": self.role,
            "result": self.result,
            "provenance": self.provenance.to_dict() if self.provenance else None,
            "error": self.error,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "TaskResult":
        if not isinstance(payload, Mapping):
            raise A2AValidationError("task result must be an object")
        provenance = payload.get("provenance")
        return cls(
            task_id=_text(payload.get("task_id"), "task_id", limit=100),
            status=str(payload.get("status") or "error")[:20],
            role=str(payload.get("role") or "")[:100],
            result=payload.get("result"),
            provenance=Provenance.from_dict(provenance) if provenance else None,
            error=str(payload.get("error") or "")[:2000],
            created_at=float(payload.get("created_at") or time.time()),
        )


def card_from_settings(
    settings: Any,
    *,
    url: str,
    version: str,
    tools: Sequence[str],
) -> AgentCard:
    """Build the local card from settings, with safe defaults."""
    get = getattr(settings, "get", None)
    name = "Jiro"
    description = "Self-hosted agentic search, scraping and research."
    instance = "jiro"
    declared_roles: Any = None
    if callable(get):
        name = str(get("a2a.name", name) or name)
        description = str(get("a2a.description", description) or description)
        instance = str(get("a2a.instance", instance) or instance)
        declared_roles = get("a2a.roles")
    from jiro.a2a.roles import DEFAULT_ROLES, normalise_roles

    roles = normalise_roles(declared_roles) if declared_roles else DEFAULT_ROLES
    return AgentCard(
        name=name,
        description=description,
        url=url,
        version=version,
        roles=roles,
        tools=tuple(dict.fromkeys(tools)),
        instance=instance,
    )
