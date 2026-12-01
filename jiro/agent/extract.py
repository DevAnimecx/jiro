"""Question parsing and deterministic value extraction.

Everything here works with no LLM and no network. The planner uses these
functions as a fallback, and as the validation layer for LLM output: a model
can propose entities and cells, but they have to survive the same rules.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, List, Sequence, Tuple

#: Words that describe the shape of the answer, not the columns.
_NON_ATTRIBUTES = {
    "output", "cite", "cites", "citing", "source", "sources", "citation",
    "citations", "answer", "respond", "response", "research", "return",
    "format", "markdown", "json", "table", "comparison", "report", "include",
    "all", "each", "every", "them", "it", "please", "using", "use", "with",
}

_STOPWORDS = {
    "the", "and", "for", "with", "from", "this", "that", "into", "about",
    "your", "their", "its", "our", "are", "was", "were", "has", "have",
    "will", "can", "may", "per", "than", "then", "also", "more", "most",
}

_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}

_BOILERPLATE = (
    "cookie", "subscribe", "sign in", "sign up", "log in", "privacy policy",
    "terms of service", "accept all", "javascript", "enable javascript",
    "browser", "navigation", "skip to content", "all rights reserved",
)

_ATTRIBUTE_HINT = re.compile(
    r"\bfor each\b\s*[:\-]?\s*|\bcolumns?\b\s*[:\-]\s*|\bfields?\b\s*[:\-]\s*",
    re.IGNORECASE,
)

_SPLIT_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")

_NUMBER_ATTRIBUTES = (
    "price", "pricing", "cost", "stars", "revenue", "funding", "users",
    "employees", "rating", "score", "downloads", "followers", "valuation",
    "founded", "year",
)


def attributes_from_question(question: str, *, limit: int = 6) -> List[str]:
    """Extract the requested comparison columns from a question.

    ``For each: pricing, features, GitHub stars`` becomes
    ``["pricing", "features", "GitHub stars"]``. When the question does not say,
    the pipeline uses one ``summary`` column instead of inventing attributes.
    """
    match = _ATTRIBUTE_HINT.search(question or "")
    if match is None:
        return []
    rest = question[match.end():]
    stop = re.search(r"\b(?:output|cite|return|respond|format|save|write)\b",
                     rest, re.IGNORECASE)
    if stop is not None:
        rest = rest[:stop.start()]
    # The list ends at the first sentence boundary after it.
    rest = re.split(r"(?<=[a-z0-9\)])\.\s", rest, maxsplit=1)[0]
    rest = rest.split("\n", 1)[0]
    parts = re.split(r",|;|\band\b", rest)
    attributes: List[str] = []
    for part in parts:
        value = _clean_attribute(part)
        if not value:
            continue
        if value.lower() in _NON_ATTRIBUTES:
            continue
        if value.lower() not in {v.lower() for v in attributes}:
            attributes.append(value)
        if len(attributes) >= limit:
            break
    return attributes


def _clean_attribute(value: str) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip(" .:;-\t")
    text = re.sub(r"^(?:the|its|their)\s+", "", text, flags=re.IGNORECASE)
    if len(text) < 2 or len(text) > 64:
        return ""
    if len(text.split()) > 6:
        return ""
    return text


def count_from_question(question: str, *, default: int = 5, maximum: int = 10) -> int:
    """How many entities the question asks for, clamped."""
    text = (question or "").lower()
    match = re.search(r"\btop\s+(\d{1,2})\b", text)
    if match is not None:
        return max(1, min(maximum, int(match.group(1))))
    match = re.search(r"\b(\d{1,2})\s+(?:competitors?|companies|tools|"
                      r"alternatives|products|vendors|results|entities)\b", text)
    if match is not None:
        return max(1, min(maximum, int(match.group(1))))
    for word, number in _NUMBER_WORDS.items():
        if re.search(rf"\btop\s+{word}\b", text):
            return max(1, min(maximum, number))
    return default


def quoted_entities(question: str, *, limit: int = 10) -> List[str]:
    """Names the user put in quotes, in order, deduplicated."""
    names: List[str] = []
    for match in re.finditer(r"[\"“”']([^\"“”'\n]{2,80})[\"“”']", question or ""):
        value = re.sub(r"\s+", " ", match.group(1)).strip(" .,:;-")
        if value and value.lower() not in {n.lower() for n in names}:
            names.append(value)
        if len(names) >= limit:
            break
    return names


def subject_from_question(question: str) -> str:
    """The thing the entities are compared *to*, when the question names it."""
    text = question or ""
    patterns = (
        r"competitors?\s+(?:to|of|for)\s+([A-Z][\w+-]*(?:\s+[A-Z][\w+-]*){0,2})",
        r"alternatives?\s+to\s+([A-Z][\w+-]*(?:\s+[A-Z][\w+-]*){0,2})",
        r"compared?\s+(?:to|with)\s+([A-Z][\w+-]*(?:\s+[A-Z][\w+-]*){0,2})",
        r"versus\s+([A-Z][\w+-]*(?:\s+[A-Z][\w+-]*){0,1})",
    )
    for pattern in patterns:
        match = re.search(pattern, text)
        if match is not None:
            return match.group(1).strip(" .,:;-")
    return ""


def entity_candidates(
    results: Iterable[Any],
    *,
    limit: int = 5,
    subject: str = "",
) -> List[str]:
    """Derive entity names from result titles, then from domains.

    This is a fallback for when no model is configured. It is intentionally
    conservative: a wrong entity produces a wasted search, so a title that
    looks like a listicle is skipped rather than guessed at.
    """
    subject_key = _key(subject)
    names: List[str] = []
    seen = set()

    def add(name: str) -> None:
        key = _key(name)
        if not key or key in seen or key == subject_key:
            return
        if len(name) < 2 or len(name) > 60:
            return
        if len(name.split()) > 6:
            return
        seen.add(key)
        names.append(name)

    for item in results:
        title = _field(item, "title")
        cleaned = _clean_title(title)
        if cleaned and _looks_like_entity(cleaned):
            add(cleaned)
        if len(names) >= limit:
            return names[:limit]

    if names:
        return names[:limit]

    for item in results:
        domain = _field(item, "domain") or _domain(_field(item, "url"))
        label = domain.split(".")[0] if domain else ""
        if label in {"www", "en", "news", "blog", "github", "medium", "reddit",
                     "youtube", "docs", "api", "app"}:
            continue
        if len(label) >= 3:
            add(label.replace("-", " ").title())
        if len(names) >= limit:
            break
    return names[:limit]


def _clean_title(title: str) -> str:
    text = re.sub(r"\s+", " ", str(title or "")).strip()
    if not text:
        return ""
    text = re.split(r"\s+(?:[-–—|·•]|::)\s+", text, maxsplit=1)[0]
    text = re.sub(r"\s*\([^)]*\)\s*$", "", text)
    text = re.sub(r"\.{2,}$", "", text)
    return text.strip(" .,:;-|")


def _looks_like_entity(value: str) -> bool:
    lower = value.lower()
    if not lower:
        return False
    banned = (" vs ", " versus ", "best ", "top ", "how ", "what ", "why ",
              "when ", "guide", "tutorial", "review", "list of", "compare",
              "alternatives", "pricing", "tools", "software", "search engine")
    return not any(token in lower for token in banned)


def _field(item: Any, name: str) -> str:
    if isinstance(item, dict):
        return str(item.get(name) or "")
    return str(getattr(item, name, "") or "")


def _domain(url: str) -> str:
    from jiro.research.urls import domain_of

    return domain_of(url)


def find_value(text: str, attribute: str, entity: str = "") -> str:
    """Pick the sentence that best answers ``attribute`` for ``entity``.

    Deterministic, bounded and auditable: the returned value is a quote from
    the page, not a paraphrase, so a reader can check it against the source.
    """
    if not text or not attribute:
        return ""
    tokens = [t for t in _tokens(attribute) if t not in _STOPWORDS]
    if not tokens:
        return ""
    entity_key = _key(entity)
    best: Tuple[float, str] = (0.0, "")
    for index, sentence in enumerate(_SPLIT_SENTENCE.split(text)):
        candidate = re.sub(r"\s+", " ", sentence).strip()
        if len(candidate) < 20 or len(candidate) > 600:
            continue
        lower = candidate.lower()
        if any(marker in lower for marker in _BOILERPLATE):
            continue
        score = 0.0
        if entity_key and entity_key in _key(candidate):
            score += 3.0
        for token in tokens:
            if token in lower:
                score += 2.0
        if any(hint in attribute.lower() for hint in _NUMBER_ATTRIBUTES) and \
                re.search(r"\d", candidate):
            score += 1.0
        if candidate.endswith(":") or len(candidate.split()) < 4:
            score -= 1.5
        score += 1.0 / (1.0 + index / 6.0)
        if score > best[0]:
            best = (score, candidate)
    if best[0] < 2.5:
        return ""
    return _trim_value(best[1], attribute)


def _trim_value(value: str, attribute: str) -> str:
    text = re.sub(r"\s+", " ", value).strip()
    text = re.sub(
        rf"^(?:{re.escape(attribute)})\s*[:\-–—]\s*", "", text,
        flags=re.IGNORECASE)
    text = text.strip(" -–—|:")
    if len(text) > 300:
        text = text[:300].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    return text


def value_key(value: str) -> str:
    """Agreement key. Two sources agree when this matches."""
    text = re.sub(r"[^a-z0-9 ]+", " ", str(value or "").lower())
    text = re.sub(r"\s+", " ", text).strip()
    return text[:120]


def _tokens(text: str) -> List[str]:
    return [t for t in re.split(r"[^a-z0-9]+", str(text or "").lower()) if t]


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def distinct_domains(domains: Sequence[str]) -> List[str]:
    seen: List[str] = []
    for domain in domains:
        value = str(domain or "").strip().lower()
        if value and value not in seen:
            seen.append(value)
    return seen


__all__ = [
    "attributes_from_question",
    "count_from_question",
    "distinct_domains",
    "entity_candidates",
    "find_value",
    "quoted_entities",
    "subject_from_question",
    "value_key",
]
