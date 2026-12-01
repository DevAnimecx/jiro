"""Composition helpers for self-healing scrapers."""

from __future__ import annotations

from typing import Any, Optional

from jiro.db import Database
from jiro.heal.builtin import register_builtin_schemas
from jiro.heal.config import HealConfig
from jiro.heal.manager import HealManager
from jiro.heal.registry import SchemaRegistry
from jiro.log import get_logger

log = get_logger("jiro.heal.app")


def _build_llm(settings: Any) -> Any:
    if settings is None:
        return None
    try:
        from jiro.ai.llm import LLM

        return LLM(settings)
    except Exception as exc:
        log.warning("heal LLM unavailable; using heuristic repair", extra={
            "error": str(exc)[:240]})
        return None


def build_heal_manager(
    settings: Any,
    db: Database,
    *,
    registry: Optional[SchemaRegistry] = None,
    config: Optional[HealConfig] = None,
    llm: Any = None,
) -> Optional[HealManager]:
    """Build a manager, or return ``None`` when healing is disabled."""
    try:
        resolved = config or HealConfig.from_settings(settings)
    except Exception as exc:
        log.error("invalid heal config; healing disabled", extra={
            "error": str(exc)[:300]})
        return None
    if not resolved.enabled:
        log.info("self-healing disabled by configuration")
        return None

    resolved_registry = registry or SchemaRegistry()
    if len(resolved_registry) == 0:
        register_builtin_schemas(resolved_registry)
    if llm is None and resolved.use_llm:
        llm = _build_llm(settings)
    return HealManager(
        db, registry=resolved_registry, config=resolved, llm=llm)


async def prepare_heal_manager(manager: Optional[HealManager]) -> None:
    if manager is None:
        return
    await manager.prepare()


__all__ = ["build_heal_manager", "prepare_heal_manager"]
