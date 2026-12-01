"""Semantic extraction: turn prose into auditable subject/predicate/object facts.

Two extractors, one contract:

* :func:`extract_facts` is deterministic and offline. It recognises a small,
  documented set of claim shapes (founded, price, is-a, supports, based-in).
  It will miss things; it will not invent them.
* :class:`LLMFactExtractor` asks the operator's configured LLM (BYOK or local
  Ollama) for JSON and falls back to the deterministic extractor on any error.

Every fact requires provenance. An unsourced claim is rejected by the memory
service, because a fact nobody can trace is indistinguishable from a guess.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from jiro.log import get_logger
from jiro.memory.errors import MemoryValidationError
from jiro.memory.types import MemoryScope, Provenance, Verification

log = get_logger("jiro.memory.semantic")

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
_PRONOUNS = frozenset({
    "it", "this", "that", "these", "those", "they", "he", "she", "we",
    "there", "here", "which", "who",
})

#: Each pattern is ``(name, compiled, confidence)``. The predicate is the
#: pattern name unless a named group overrides it.
_PATTERNS: Tuple[Tuple[str, re.Pattern, float], ...] = (
    ("founded_in", re.compile(
        r"^(?P<subject>.{2,80}?)\s+(?:was|were)\s+founded\s+in\s+"
        r"(?P<object>\d{4})$", re.IGNORECASE), 0.72),
    ("price", re.compile(
        r"^(?P<subject>.{2,80}?)\s+(?:costs?|is\s+priced\s+at|priced\s+at)\s+"
        r"(?P<object>(?:US)?\$?\s?\d[\d,.]*(?:\s?(?:USD|EUR|GBP|INR|"
        r"per\s+month|/mo|/month))?)$", re.IGNORECASE), 0.65),
    ("based_in", re.compile(
        r"^(?P<subject>.{2,80}?)\s+(?:is\s+)?(?:based|located|headquartered)"
        r"\s+in\s+(?P<object>.{2,80})$", re.IGNORECASE), 0.62),
    ("supports", re.compile(
        r"^(?P<subject>.{2,80}?)\s+(?:supports?|offers?|provides?)\s+"
        r"(?P<object>.{2,80})$", re.IGNORECASE), 0.55),
    ("is_a", re.compile(
        r"^(?P<subject>.{2,80}?)\s+(?:is|are)\s+(?:a|an|the)\s+"
        r"(?P<object>.{2,80})$", re.IGNORECASE), 0.58),
)


@dataclass(frozen=True)
class ExtractedFact:
    subject: str
    predicate: str
    object: str
    confidence: float
    sentence: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "subject": self.subject,
            "predicate": self.predicate,
            "object": self.object,
            "confidence": round(self.confidence, 4),
            "sentence": self.sentence,
        }


def _clean_sentence(raw: str) -> str:
    text = raw.strip().lstrip("-*0123456789. )(").strip()
    text = text.strip("\"'` ")
    text = re.sub(r"\s+", " ", text)
    # The splitter keeps the sentence terminator. It is punctuation, not part
    # of the claim, and leaving it on breaks every end-anchored pattern.
    return text.rstrip(".!?")


def _valid_subject(value: str) -> bool:
    subject = value.strip().strip("\"'` ")
    if len(subject) < 2 or len(subject) > 80:
        return False
    if subject.split()[0].lower() in _PRONOUNS:
        return False
    if subject.lower().startswith(("the ", "a ", "an ")):
        subject = subject.split(" ", 1)[1]
    return bool(subject) and (subject[0].isupper() or subject[0].isdigit())


def _valid_object(value: str) -> bool:
    obj = value.strip().strip("\"'` .,;:")
    return 2 <= len(obj) <= 120 and not obj.lower().startswith(
        ("it ", "this ", "that "))


def extract_facts(text: str, *, max_facts: int = 10) -> List[ExtractedFact]:
    """Deterministic, offline extraction over a bounded number of sentences."""
    if not text:
        return []
    facts: List[ExtractedFact] = []
    seen = set()
    for raw in _SENTENCE_SPLIT.split(text)[:400]:
        sentence = _clean_sentence(raw)
        if not 8 <= len(sentence) <= 400:
            continue
        for predicate, pattern, confidence in _PATTERNS:
            match = pattern.match(sentence)
            if not match:
                continue
            subject = match.group("subject").strip(" ,;:")
            obj = match.group("object").strip(" ,;:")
            if not _valid_subject(subject) or not _valid_object(obj):
                continue
            key = (subject.casefold(), predicate, obj.casefold())
            if key in seen:
                continue
            seen.add(key)
            facts.append(ExtractedFact(
                subject=subject[:200],
                predicate=predicate,
                object=obj[:500],
                confidence=confidence,
                sentence=sentence[:400],
            ))
            if len(facts) >= max_facts:
                return facts
            break
    return facts


class LLMFactExtractor:
    """Extract facts with the operator's LLM, falling back deterministically."""

    SYSTEM = (
        "Extract factual claims from the text. Return ONLY a JSON array. "
        "Each item must be {\"subject\": str, \"predicate\": str, "
        "\"object\": str, \"confidence\": number between 0 and 1}. "
        "Use short lowercase snake_case predicates. Do not invent facts. "
        "Return [] when the text contains no clear claims."
    )

    def __init__(self, llm: Any) -> None:
        self._llm = llm

    async def extract(
        self, text: str, *, source_url: str = "", max_facts: int = 10,
    ) -> List[ExtractedFact]:
        if not getattr(self._llm, "available", False) or not text.strip():
            return extract_facts(text, max_facts=max_facts)
        prompt = (
            f"Source URL: {source_url or 'unknown'}\n"
            f"Extract at most {max_facts} claims.\n\nText:\n{text[:12000]}"
        )
        try:
            answer = await self._llm.complete(
                [{"role": "user", "content": prompt}], system=self.SYSTEM)
            payload = _parse_json_array(answer)
        except Exception as exc:
            log.warning("LLM fact extraction failed; using deterministic "
                        "extractor", extra={"error": str(exc)[:200]})
            return extract_facts(text, max_facts=max_facts)

        facts: List[ExtractedFact] = []
        for item in payload[:max_facts]:
            if not isinstance(item, dict):
                continue
            subject = str(item.get("subject", "")).strip()
            predicate = str(item.get("predicate", "")).strip()
            obj = str(item.get("object", "")).strip()
            if not subject or not predicate or not obj:
                continue
            try:
                confidence = max(0.0, min(float(item.get("confidence", 0.5)), 1.0))
            except (TypeError, ValueError):
                confidence = 0.5
            facts.append(ExtractedFact(
                subject=subject[:200], predicate=predicate[:100],
                object=obj[:500], confidence=confidence,
            ))
        return facts or extract_facts(text, max_facts=max_facts)


def _parse_json_array(answer: str) -> List[Any]:
    text = (answer or "").strip()
    if text.startswith("```"):
        text = text.split("```")[1]
        if text.lstrip().startswith("json"):
            text = text.lstrip()[4:]
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("LLM response did not contain a JSON array")
    payload = json.loads(text[start:end + 1])
    if not isinstance(payload, list):
        raise ValueError("LLM response was not a list")
    return payload


async def ingest_facts(
    service: Any,
    facts: Iterable[ExtractedFact],
    *,
    scope: MemoryScope,
    source_url: str = "",
    source_kind: str = "url",
    source_id: Optional[str] = None,
    verification: Verification = Verification.EXTRACTED,
    tags: Sequence[str] = ("extracted",),
    now: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Persist extracted facts, one provenance record each.

    A fact that fails validation is reported as ``stored: false`` rather than
    aborting the batch. The contradiction list comes from the service and is
    never resolved here.
    """
    observed = time.time() if now is None else float(now)
    identifier = source_id or source_url or "unknown"
    results: List[Dict[str, Any]] = []
    for fact in facts:
        provenance = (Provenance(
            source_kind=source_kind,
            source_id=identifier,
            source_url=source_url or None,
            method="extracted",
            observed_at=observed,
        ),)
        try:
            record, contradictions = await service.record_fact(
                fact.subject, fact.predicate, fact.object,
                scope=scope,
                confidence=fact.confidence,
                verification=verification,
                provenance=provenance,
                tags=tags,
            )
        except MemoryValidationError as exc:
            results.append({
                "subject": fact.subject,
                "predicate": fact.predicate,
                "object": fact.object,
                "stored": False,
                "error": exc.message,
            })
            continue
        results.append({
            "subject": fact.subject,
            "predicate": fact.predicate,
            "object": fact.object,
            "stored": True,
            "memory_id": record.id,
            "created": record.version == 1,
            "contradictions": [c.to_dict() for c in contradictions],
        })
    return results


__all__ = [
    "ExtractedFact",
    "LLMFactExtractor",
    "extract_facts",
    "ingest_facts",
]
