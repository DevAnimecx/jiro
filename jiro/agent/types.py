"""Data types for ``jiro agent``.

The report is the contract between the pipeline, the CLI, the saved JSON and
the memory layer. It is deliberately plain: dataclasses in, JSON out, no
transport objects.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

SCHEMA_VERSION = 1
_ISO_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def to_iso(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    return time.strftime(_ISO_FORMAT, time.gmtime(ts))


@dataclass
class Source:
    """One page the run could cite."""

    id: int
    url: str
    title: str = ""
    domain: str = ""
    engine: str = ""
    snippet: str = ""
    text: str = ""
    fetched: bool = False
    trust: float = 0.5
    entity: str = ""

    @property
    def excerpt(self) -> str:
        return self.text or self.snippet

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "url": self.url,
            "title": self.title,
            "domain": self.domain,
            "engine": self.engine,
            "snippet": self.snippet,
            "fetched": self.fetched,
            "trust": round(float(self.trust), 4),
            "entity": self.entity,
        }


@dataclass
class Cell:
    """One entity/attribute intersection."""

    entity: str
    attribute: str
    value: str = ""
    confidence: float = 0.0
    sources: List[int] = field(default_factory=list)
    domains: List[str] = field(default_factory=list)
    contested: bool = False

    @property
    def filled(self) -> bool:
        return bool(self.value.strip())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "entity": self.entity,
            "attribute": self.attribute,
            "value": self.value,
            "confidence": round(float(self.confidence), 4),
            "sources": list(self.sources),
            "domains": list(self.domains),
            "contested": self.contested,
        }


@dataclass
class Step:
    """One stage of the pipeline, with its real duration."""

    name: str
    status: str
    detail: str = ""
    elapsed_ms: float = 0.0
    data: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        payload = {
            "name": self.name,
            "status": self.status,
            "detail": self.detail,
            "elapsed_ms": round(float(self.elapsed_ms), 2),
        }
        if self.data:
            payload["data"] = self.data
        return payload


@dataclass
class Report:
    """A complete research run."""

    question: str
    answer: str = ""
    entities: List[str] = field(default_factory=list)
    attributes: List[str] = field(default_factory=list)
    cells: List[Cell] = field(default_factory=list)
    sources: List[Source] = field(default_factory=list)
    steps: List[Step] = field(default_factory=list)
    generated_at: float = field(default_factory=time.time)
    elapsed_ms: float = 0.0
    cached: bool = False
    memory_id: Optional[str] = None
    trust_updated: List[str] = field(default_factory=list)
    llm_provider: str = "extractive-fallback"
    llm_used: bool = False
    contradictions: List[Dict[str, Any]] = field(default_factory=list)
    artifacts: Dict[str, str] = field(default_factory=dict)
    schema_version: int = SCHEMA_VERSION

    # ------------------------------------------------------------------ views
    def source(self, source_id: int) -> Optional[Source]:
        for item in self.sources:
            if item.id == source_id:
                return item
        return None

    def cell(self, entity: str, attribute: str) -> Optional[Cell]:
        for item in self.cells:
            if item.entity == entity and item.attribute == attribute:
                return item
        return None

    def cited_source_ids(self) -> List[int]:
        seen: List[int] = []

        def add(value: Any) -> None:
            try:
                source_id = int(value)
            except (TypeError, ValueError):
                return
            if source_id and source_id not in seen:
                seen.append(source_id)

        for cell in self.cells:
            for source_id in cell.sources:
                add(source_id)
        for token in _citation_tokens(self.answer):
            add(token)
        return sorted(seen)

    def cited_sources(self) -> List[Source]:
        return [self.source(i) for i in self.cited_source_ids() if self.source(i)]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "question": self.question,
            "answer": self.answer,
            "entities": list(self.entities),
            "attributes": list(self.attributes),
            "rows": [
                {
                    "entity": entity,
                    "cells": {
                        attribute: (
                            self.cell(entity, attribute).to_dict()
                            if self.cell(entity, attribute) is not None else None
                        )
                        for attribute in self.attributes
                    },
                }
                for entity in self.entities
            ],
            "sources": [source.to_dict() for source in self.sources],
            "cited_source_ids": self.cited_source_ids(),
            "steps": [step.to_dict() for step in self.steps],
            "generated_at": to_iso(self.generated_at),
            "generated_at_epoch": self.generated_at,
            "elapsed_ms": round(float(self.elapsed_ms), 2),
            "cached": self.cached,
            "memory_id": self.memory_id,
            "trust_updated": list(self.trust_updated),
            "llm": {"used": self.llm_used, "provider": self.llm_provider},
            "contradictions": list(self.contradictions),
            "artifacts": dict(self.artifacts),
        }

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "Report":
        """Rebuild a report from saved JSON. Unknown fields are ignored."""
        report = cls(
            question=str(payload.get("question") or ""),
            answer=str(payload.get("answer") or ""),
            entities=[str(x) for x in payload.get("entities") or []],
            attributes=[str(x) for x in payload.get("attributes") or []],
            elapsed_ms=float(payload.get("elapsed_ms") or 0.0),
            cached=bool(payload.get("cached")),
            memory_id=payload.get("memory_id"),
            trust_updated=[str(x) for x in payload.get("trust_updated") or []],
            llm_provider=str((payload.get("llm") or {}).get("provider") or ""),
            llm_used=bool((payload.get("llm") or {}).get("used")),
            contradictions=list(payload.get("contradictions") or []),
            artifacts=dict(payload.get("artifacts") or {}),
            schema_version=int(payload.get("schema_version") or SCHEMA_VERSION),
        )
        generated = payload.get("generated_at_epoch")
        report.generated_at = float(generated) if generated else time.time()
        for item in payload.get("sources") or []:
            report.sources.append(Source(
                id=int(item.get("id") or 0),
                url=str(item.get("url") or ""),
                title=str(item.get("title") or ""),
                domain=str(item.get("domain") or ""),
                engine=str(item.get("engine") or ""),
                snippet=str(item.get("snippet") or ""),
                fetched=bool(item.get("fetched")),
                trust=float(item.get("trust") or 0.5),
                entity=str(item.get("entity") or ""),
            ))
        for row in payload.get("rows") or []:
            entity = str(row.get("entity") or "")
            for attribute, raw in (row.get("cells") or {}).items():
                if not isinstance(raw, dict):
                    continue
                report.cells.append(Cell(
                    entity=entity,
                    attribute=str(attribute),
                    value=str(raw.get("value") or ""),
                    confidence=float(raw.get("confidence") or 0.0),
                    sources=[int(x) for x in raw.get("sources") or []],
                    domains=[str(x) for x in raw.get("domains") or []],
                    contested=bool(raw.get("contested")),
                ))
        for item in payload.get("steps") or []:
            if isinstance(item, dict):
                report.steps.append(Step(
                    name=str(item.get("name") or ""),
                    status=str(item.get("status") or ""),
                    detail=str(item.get("detail") or ""),
                    elapsed_ms=float(item.get("elapsed_ms") or 0.0),
                ))
        return report


def _citation_tokens(text: str) -> Sequence[int]:
    import re

    return [
        int(match.group(1))
        for match in re.finditer(r"\[(\d{1,3})\]", text or "")
    ]


__all__ = [
    "Cell",
    "Report",
    "SCHEMA_VERSION",
    "Source",
    "Step",
    "to_iso",
]
