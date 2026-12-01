"""Query planning for ``jiro agent``.

Two inputs decide the plan: the question (attributes, quoted entities, the
subject) and the first page of search results (candidate entities). A model is
used when one is configured, but only to choose names that already appeared in
the results. It cannot invent an entity, which keeps the run honest and cheap.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Sequence, Tuple

from jiro.agent.extract import (
    attributes_from_question,
    entity_candidates,
    quoted_entities,
)


@dataclass
class Plan:
    entities: List[str]
    attributes: List[str]
    queries: List[Tuple[str, str]] = field(default_factory=list)
    origin: str = "search"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "entities": list(self.entities),
            "attributes": list(self.attributes),
            "queries": [
                {"entity": entity, "query": query}
                for entity, query in self.queries
            ],
            "origin": self.origin,
        }


def parse_json(text: str) -> Any:
    """Best-effort JSON from a model reply. Returns ``None`` on failure."""
    if not text:
        return None
    body = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", body, re.DOTALL)
    if fence is not None:
        body = fence.group(1).strip()
    for opener, closer in (("{", "}"), ("[", "]")):
        start = body.find(opener)
        end = body.rfind(closer)
        if start == -1 or end <= start:
            continue
        try:
            return json.loads(body[start:end + 1])
        except (ValueError, TypeError):
            continue
    return None


def build_queries(
    entities: Sequence[str],
    attributes: Sequence[str],
    *,
    subject: str = "",
) -> List[Tuple[str, str]]:
    """One search per entity, carrying every requested attribute."""
    queries: List[Tuple[str, str]] = []
    seen = set()
    for entity in entities:
        name = re.sub(r"\s+", " ", str(entity or "")).strip()
        if not name:
            continue
        if list(attributes) == ["summary"]:
            query = f"{name} {subject}".strip() if subject else f"{name} overview"
        else:
            query = f"{name} {' '.join(attributes)}"
        query = re.sub(r"\s+", " ", query).strip()[:200]
        key = query.lower()
        if key in seen:
            continue
        seen.add(key)
        queries.append((name, query))
    return queries


async def build_plan(
    question: str,
    *,
    candidates: Sequence[Any],
    llm: Any = None,
    limit: int = 5,
    subject: str = "",
) -> Plan:
    attributes = attributes_from_question(question) or ["summary"]

    quoted = quoted_entities(question)
    if len(quoted) >= 2:
        entities = quoted[:limit]
        origin = "question"
    else:
        names = list(candidates)
        origin = "search"
        if names and llm is not None and getattr(llm, "available", False):
            chosen = await _entities_with_llm(
                question, names, llm=llm, limit=limit, subject=subject)
            if chosen:
                entities = chosen
                origin = "llm"
            else:
                entities = entity_candidates(
                    names, limit=limit, subject=subject)
        else:
            entities = entity_candidates(names, limit=limit, subject=subject)

    if not entities:
        entities = []
    entities = _unique(entities)[:limit]
    return Plan(
        entities=entities,
        attributes=attributes,
        queries=build_queries(entities, attributes, subject=subject),
        origin=origin,
    )


async def _entities_with_llm(
    question: str,
    candidates: Sequence[Any],
    *,
    llm: Any,
    limit: int,
    subject: str,
) -> List[str]:
    lines: List[str] = []
    for index, item in enumerate(candidates[:24], start=1):
        if isinstance(item, dict):
            title = str(item.get("title") or "")
            url = str(item.get("url") or "")
        else:
            title = str(getattr(item, "title", "") or "")
            url = str(getattr(item, "link", "") or "")
        lines.append(f"{index}. {title} ({url})")
    prompt = (
        f"Question: {question}\n\n"
        f"Search result titles:\n" + "\n".join(lines) + "\n\n"
        f"Choose up to {limit} distinct named entities (companies, products or "
        f"people) that the question asks to compare. Use only names that appear "
        f"in the titles above."
        + (f" Exclude the subject '{subject}'." if subject else "")
        + ' Reply as JSON only: {"entities": ["name", "name"]}.'
    )
    try:
        reply = await llm.complete(
            [{"role": "user", "content": prompt}],
            system="You are a research planner. Reply with JSON only, no prose.",
        )
    except Exception:
        return []
    payload = parse_json(reply)
    if isinstance(payload, dict):
        values = payload.get("entities")
    elif isinstance(payload, list):
        values = payload
    else:
        values = None
    if not isinstance(values, list):
        return []
    names: List[str] = []
    subject_key = _key(subject)
    for value in values:
        if not isinstance(value, str):
            continue
        name = re.sub(r"\s+", " ", value).strip(" .,:;-")
        if len(name) < 2 or len(name) > 60:
            continue
        if _key(name) == subject_key:
            continue
        names.append(name)
        if len(names) >= limit:
            break
    return _unique(names)


def _unique(values: Sequence[str]) -> List[str]:
    seen = set()
    result: List[str] = []
    for value in values:
        key = _key(value)
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(value)
    return result


def _key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


__all__ = [
    "Plan",
    "build_plan",
    "build_queries",
    "parse_json",
]
