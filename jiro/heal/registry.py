"""In-memory registry of the schema each scraper is currently using."""

from __future__ import annotations

from typing import Dict, List, Optional

from jiro.heal.types import ScraperSchema


class SchemaRegistry:
    def __init__(self) -> None:
        self._schemas: Dict[str, ScraperSchema] = {}

    def register(self, schema: ScraperSchema) -> ScraperSchema:
        self._schemas[schema.name] = schema
        return schema

    def put(self, schema: ScraperSchema) -> ScraperSchema:
        return self.register(schema)

    def get(self, scraper: str) -> Optional[ScraperSchema]:
        return self._schemas.get(scraper)

    def names(self) -> List[str]:
        return sorted(self._schemas)

    def all(self) -> List[ScraperSchema]:
        return [self._schemas[name] for name in self.names()]

    def __len__(self) -> int:
        return len(self._schemas)

    def __contains__(self, scraper: object) -> bool:
        return scraper in self._schemas


__all__ = ["SchemaRegistry"]
