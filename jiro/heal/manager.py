"""The repair loop: detect, repair, validate, patch or fall back."""

from __future__ import annotations

import time
from typing import Any, Callable, List, Optional

from jiro.db import Database
from jiro.heal.config import HealConfig
from jiro.heal.detector import detect_failure
from jiro.heal.fallback import fallback_outcome, fallback_patch
from jiro.heal.patch import HealStore
from jiro.heal.registry import SchemaRegistry
from jiro.heal.repair import repair_schema
from jiro.heal.types import (
    HealOutcome,
    HealPatch,
    HealStatus,
    ScraperSchema,
    new_patch_id,
    schema_diff,
)
from jiro.heal.validate import validate_schema
from jiro.log import get_logger

log = get_logger("jiro.heal.manager")


class HealManager:
    """Owns the current schemas and the repair history."""

    def __init__(
        self,
        db: Database,
        *,
        store: Optional[HealStore] = None,
        registry: Optional[SchemaRegistry] = None,
        config: Optional[HealConfig] = None,
        llm: Any = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._db = db
        self._store = store or HealStore(db, clock=clock)
        self._registry = registry or SchemaRegistry()
        self._config = config or HealConfig()
        self._llm = llm
        self._clock = clock

    @property
    def store(self) -> HealStore:
        return self._store

    @property
    def registry(self) -> SchemaRegistry:
        return self._registry

    @property
    def config(self) -> HealConfig:
        return self._config

    async def prepare(self) -> None:
        """Verify the tables and load the last accepted schema per scraper."""
        await self._store.verify_schema()
        for schema in await self._store.all_schemas():
            self._registry.put(schema)

    def register(self, schema: ScraperSchema) -> ScraperSchema:
        return self._registry.register(schema)

    async def observe(
        self,
        scraper: str,
        html: str,
        *,
        url: str = "",
        error: Optional[BaseException] = None,
        status_code: Optional[int] = None,
        dry_run: bool = False,
        capture: bool = True,
    ) -> HealOutcome:
        """Run one scrape-cycle check and heal if the page no longer matches.

        ``capture`` stores the page as a validation sample. ``dry_run`` computes
        and validates a candidate without changing the active schema.
        """
        if not self._config.enabled:
            return HealOutcome(
                scraper=scraper, status="skipped",
                message="healing is disabled")

        schema = self._registry.get(scraper)
        if schema is None:
            schema = await self._store.current(scraper)
        if schema is None:
            return HealOutcome(
                scraper=scraper, status="skipped",
                message="no schema registered for this scraper")
        if capture and html:
            await self._store.add_sample(
                scraper, html, url=url,
                max_samples=self._config.max_samples)

        failure = detect_failure(
            scraper, html, schema, error=error, status_code=status_code)
        if failure is None:
            return HealOutcome(
                scraper=scraper, status="healthy", schema=schema,
                message="selectors still match")

        if not failure.healable:
            patch = fallback_patch(
                schema, None, reason=failure.detail, failure=failure,
                now=self._clock())
            await self._store.record_patch(patch)
            return fallback_outcome(
                schema, message=failure.detail, failure=failure, patch=patch)

        samples = await self._store.samples(
            scraper, limit=max(3, self._config.min_samples))
        if len(samples) < self._config.min_samples:
            reason = (
                f"need {self._config.min_samples} sample pages, have "
                f"{len(samples)}")
            patch = fallback_patch(
                schema, None, reason=reason, failure=failure,
                now=self._clock())
            await self._store.record_patch(patch)
            return fallback_outcome(
                schema, message=reason, failure=failure, patch=patch)

        candidate = await repair_schema(
            schema, html, failure,
            llm=self._llm if self._config.use_llm else None,
            max_dom_chars=self._config.max_dom_chars,
        )
        report = validate_schema(
            candidate.schema, samples,
            min_pass_rate=self._config.min_pass_rate)

        if not report.passed:
            reason = (
                f"candidate passed {report.passed_pages}/{report.pages} "
                f"pages (need {self._config.min_pass_rate:.0%})")
            patch = fallback_patch(
                schema, candidate, reason=reason, failure=failure,
                report=report, now=self._clock())
            await self._store.record_patch(patch)
            return fallback_outcome(
                schema, message=reason, failure=failure, patch=patch,
                report=report)

        patch = HealPatch(
            id=new_patch_id(),
            scraper=scraper,
            status=HealStatus.DRY_RUN if dry_run else HealStatus.APPLIED,
            before=schema,
            after=candidate.schema,
            diff=schema_diff(schema, candidate.schema),
            pass_rate=report.pass_rate,
            sample_count=report.pages,
            source=candidate.source,
            review_required=False,
            created_at=self._clock(),
        )
        if dry_run:
            return HealOutcome(
                scraper=scraper, status="dry_run",
                message=(
                    f"would update {len(candidate.changed_fields)} selector(s) "
                    f"({report.passed_pages}/{report.pages} pages pass)"),
                failure=failure, patch=patch, schema=candidate.schema,
                report=report)

        await self._store.save_schema(candidate.schema)
        await self._store.record_patch(patch)
        self._registry.put(candidate.schema)
        log.info("scraper repaired", extra={
            "scraper": scraper,
            "from_version": schema.version,
            "to_version": candidate.schema.version,
            "source": candidate.source,
            "pass_rate": report.pass_rate,
            "changed": candidate.changed_fields,
            "diff": patch.diff[:4_000],
        })
        return HealOutcome(
            scraper=scraper, status="applied",
            message=(
                f"updated {len(candidate.changed_fields)} selector(s); "
                f"{report.passed_pages}/{report.pages} pages pass"),
            failure=failure, patch=patch, schema=candidate.schema,
            report=report)

    async def heal(
        self, scraper: str, *, dry_run: bool = False,
    ) -> HealOutcome:
        samples = await self._store.samples(
            scraper, limit=max(3, self._config.min_samples))
        if not samples:
            return HealOutcome(
                scraper=scraper, status="skipped",
                message="no sample pages captured for this scraper")
        newest = samples[0]
        return await self.observe(
            scraper, newest.html, url=newest.url, dry_run=dry_run,
            capture=False)

    async def heal_all(self, *, dry_run: bool = False) -> List[HealOutcome]:
        outcomes: List[HealOutcome] = []
        for schema in self._registry.all():
            outcomes.append(await self.heal(
                schema.name, dry_run=dry_run))
        return outcomes

    async def history(
        self, scraper: Optional[str] = None, *, limit: int = 50,
    ) -> List[HealPatch]:
        return await self._store.history(scraper, limit=limit)


__all__ = ["HealManager"]
