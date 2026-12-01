"""Composition helpers for the web query surface."""

from __future__ import annotations

from typing import Any, Optional

from jiro.db import Database
from jiro.log import get_logger
from jiro.memory.trust import TrustStore
from jiro.query.config import WebQueryConfig
from jiro.query.executor import WebQueryExecutor
from jiro.trust.graph import TrustEngine

log = get_logger("jiro.query.app")


def build_web_query_executor(
    settings: Any,
    db: Optional[Database],
    orchestrator: Any,
    *,
    scraper: Any = None,
    config: Optional[WebQueryConfig] = None,
) -> Optional[WebQueryExecutor]:
    """Build an executor, or return ``None`` when web_query is disabled."""
    try:
        resolved = config or WebQueryConfig.from_settings(settings)
    except Exception as exc:
        log.error("invalid web_query config; query surface disabled", extra={
            "error": str(exc)[:300]})
        return None
    if not resolved.enabled:
        return None

    trust = None
    if db is not None:
        raw = getattr(settings, "raw", {}) or {}
        prior = ((raw.get("memory") or {}).get("trust") or {})
        try:
            store = TrustStore(
                db,
                prior_alpha=float(prior.get("prior_alpha", 2.0)),
                prior_beta=float(prior.get("prior_beta", 2.0)),
            )
            trust = TrustEngine(db, store=store)
        except Exception as exc:
            log.warning("trust graph unavailable; using neutral trust", extra={
                "error": str(exc)[:240]})
    return WebQueryExecutor(
        settings, orchestrator, scraper=scraper, trust=trust, config=resolved)


__all__ = ["build_web_query_executor"]
