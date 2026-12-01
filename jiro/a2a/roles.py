"""Role definitions for delegated work.

A role is a named, auditable subset of Jiro's tools. Delegation is only useful
if the caller can say "this peer may search and scrape, but may not touch
social or administration", so the allowlist is the security boundary - not a
hint passed in the task.

Every tool named here exists in :func:`jiro.ai.tools.mcp_tools`. A test asserts
that, so a renamed tool cannot silently widen or break a role.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, Tuple

from .protocol import A2ARoleError


@dataclass(frozen=True)
class Role:
    name: str
    description: str
    tools: Tuple[str, ...]

    def allows(self, tool: str) -> bool:
        return tool in self.tools

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "tools": list(self.tools),
        }


ROLES: Dict[str, Role] = {
    "researcher": Role(
        name="researcher",
        description="Search, read pages, run cited research and web queries.",
        tools=("search", "get_context", "scrape", "search_graph", "web_query"),
    ),
    "social": Role(
        name="social",
        description="Search and scrape social platforms in batches.",
        tools=("social_search", "social_scrape", "social_batch"),
    ),
    "compliance": Role(
        name="compliance",
        description="Check claims against sources and trust evidence.",
        tools=("web_query", "search", "search_graph", "get_context"),
    ),
    "monitoring": Role(
        name="monitoring",
        description="Read health, cache and task state without changing it.",
        tools=("monitor_status", "health_check", "cache_stats", "task_status"),
    ),
}

DEFAULT_ROLES: Tuple[str, ...] = tuple(ROLES)


def normalise_role(value: Any) -> str:
    name = str(value or "researcher").strip().lower()
    if name not in ROLES:
        raise A2ARoleError(
            f"unknown role {name!r}; choose from {', '.join(sorted(ROLES))}")
    return name


def normalise_roles(values: Iterable[Any] | Any) -> Tuple[str, ...]:
    if values is None:
        return DEFAULT_ROLES
    if isinstance(values, str):
        values = [item.strip() for item in values.split(",") if item.strip()]
    result = []
    for value in values:
        name = normalise_role(value)
        if name not in result:
            result.append(name)
    return tuple(result)


def role(name: Any) -> Role:
    return ROLES[normalise_role(name)]


def tools_for(name: Any) -> Tuple[str, ...]:
    return role(name).tools


def load_roles(settings: Any = None) -> Tuple[str, ...]:
    """Roles this instance advertises, from ``a2a.roles`` when present."""
    if settings is None:
        return DEFAULT_ROLES
    declared = settings.get("a2a.roles") if hasattr(settings, "get") else None
    return normalise_roles(declared) if declared else DEFAULT_ROLES


def check_tool(name: Any, tool: str) -> str:
    allowed = tools_for(name)
    if tool not in allowed:
        raise A2ARoleError(
            f"role {normalise_role(name)!r} may not call {tool!r}; "
            f"allowed: {', '.join(allowed)}")
    return tool


__all__ = [
    "DEFAULT_ROLES",
    "ROLES",
    "Role",
    "check_tool",
    "load_roles",
    "normalise_role",
    "normalise_roles",
    "role",
    "tools_for",
]
