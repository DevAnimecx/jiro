"""Wire ``jiro agent`` to real infrastructure.

The pipeline takes injected dependencies so it is testable. This module is the
only place that constructs them from settings: one database, one scraping
client, one memory stack, one trust engine.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from jiro.agent.pipeline import ResearchAgent
from jiro.ai.llm import LLM
from jiro.cache import CacheManager
from jiro.config import Settings
from jiro.db import Database
from jiro.memory.app import build_memory_service
from jiro.research.config import ResearchConfig
from jiro.research.fetch import SourceFetcher
from jiro.scraping.client import ScrapingClient
from jiro.scraping.engines import SearchOrchestrator
from jiro.trust.graph import TrustEngine


def _owner() -> Optional[str]:
    for name in ("JIRO_AGENT_OWNER", "JIRO_THREAD_OWNER"):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return None


@dataclass
class AgentRuntime:
    settings: Settings
    db: Database
    client: ScrapingClient
    agent: ResearchAgent
    memory_stack: Any = None
    trust: Any = None

    async def close(self) -> None:
        try:
            await self.client.close()
        finally:
            if self.memory_stack is not None:
                await self.memory_stack.close()
            await self.db.close()


async def build_runtime(
    settings: Optional[Settings] = None,
    *,
    config: Optional[str] = None,
    out_dir: Optional[Path] = None,
    engine: str = "auto",
    use_memory: bool = True,
    use_trust: bool = True,
    use_llm: bool = True,
) -> AgentRuntime:
    if settings is None:
        settings = Settings.load(config) if config else Settings.load()
    resolved = settings
    db = Database(resolved.db_path)
    await db.connect()

    client = ScrapingClient(resolved)
    cache = CacheManager(
        db if resolved.cache_type == "sqlite" else None,
        memory=resolved.cache_type == "memory",
        ttl=resolved.cache_ttl,
    )
    orchestrator = SearchOrchestrator(resolved, client, cache)

    stack = None
    if use_memory or use_trust:
        try:
            stack = await build_memory_service(resolved, db)
        except Exception:
            stack = None

    trust = None
    if use_trust:
        trust_db = (stack.database if stack is not None else None) or db
        trust = TrustEngine(
            trust_db, store=(stack.trust if stack is not None else None))

    fetcher = SourceFetcher(ResearchConfig.from_settings(resolved), client)
    llm = LLM(resolved) if use_llm else None
    agent = ResearchAgent(
        resolved,
        orchestrator=orchestrator,
        fetcher=fetcher,
        llm=llm,
        memory=(stack.service if stack is not None and use_memory else None),
        trust=trust,
        owner_key_id=_owner(),
        engine=engine,
        out_dir=out_dir,
    )
    return AgentRuntime(
        settings=resolved,
        db=db,
        client=client,
        agent=agent,
        memory_stack=stack,
        trust=trust,
    )


__all__ = ["AgentRuntime", "build_runtime"]
