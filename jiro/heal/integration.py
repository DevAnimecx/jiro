"""A small adapter that makes an existing CSS extractor healable.

The manager is transport-free; this is the one place a scrape cycle is tied to
it. Any fetcher returning HTML can be wrapped without changing the scraper.
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable, Dict, List, Optional

from jiro.heal.extract import extract_records
from jiro.heal.manager import HealManager
from jiro.heal.types import HealOutcome, ScraperSchema

FetchFn = Callable[[str], Awaitable[str]]


class HealableExtractor:
    def __init__(
        self,
        schema: ScraperSchema,
        fetch: FetchFn,
        *,
        healer: Optional[HealManager] = None,
    ) -> None:
        self.schema = schema
        self._fetch = fetch
        self._healer = healer

    async def scrape(self, url: str) -> List[Dict[str, Any]]:
        html = await self._fetch(url)
        records = extract_records(html, self.schema)
        if self._healer is None:
            return records
        # Every page is captured, healthy or not: the repair needs several
        # pages of the current layout before it can accept a candidate.
        outcome: HealOutcome = await self._healer.observe(
            self.schema.name, html, url=url, capture=True)
        if outcome.schema is not None and outcome.changed:
            self.schema = outcome.schema
            records = extract_records(html, self.schema)
        return records


__all__ = ["FetchFn", "HealableExtractor"]
