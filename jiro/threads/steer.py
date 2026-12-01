"""Mid-flight instruction parsing for research threads.

Steering is intentionally a small, deterministic grammar rather than an LLM
call. A thread may be running while the user types "narrow to India only"; that
instruction has to take effect in milliseconds, offline, and identically on
every run. When the grammar does not recognise a phrase it records the text as a
note instead of guessing -- a wrong guess silently changes the research
question, which is worse than doing nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit

from jiro.threads.errors import ThreadValidationError
from jiro.threads.types import SteeringAction

_URL = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_WHITESPACE = re.compile(r"\s+")
_TRAILING = ".,;:!?)]}'\""

#: Phrases that mean "stop now and give me what you have". Checked before the
#: softer pause phrases so "stop and return" cannot be read as a pause.
_STOP = re.compile(
    r"\b(stop|halt|finish now|wrap up|wrap it up|return what you have|"
    r"that'?s enough|no more|enough)\b",
    re.IGNORECASE,
)
_PAUSE = re.compile(
    r"\b(pause|hold|wait|suspend|freeze|resume later)\b", re.IGNORECASE)
_CANCEL = re.compile(
    r"\b(cancel|abort|kill|discard|throw it away|forget it)\b", re.IGNORECASE)

_ADD_SOURCE = re.compile(
    r"\b(?:add|include|use|read|fetch)\s+(?:this\s+)?(?:source|url|page|link)"
    r"\s*[:\-]?\s*(?P<value>.+)$",
    re.IGNORECASE,
)
_SOURCE_URL = re.compile(
    r"\b(?:add|include|use|read|fetch)\s+(?P<value>https?://\S+)$",
    re.IGNORECASE,
)
_NARROW = re.compile(
    r"\b(?:narrow(?:\s+(?:it|this|the\s+research))?\s+to|"
    r"focus(?:\s+(?:it|this))?\s+on|restrict(?:\s+(?:it|this))?\s+to|"
    r"only\s+(?:look\s+at|research|consider)|limit(?:\s+(?:it|this))?\s+to)"
    r"\s+(?P<value>.+)$",
    re.IGNORECASE,
)
_ADD_QUERY = re.compile(
    r"\b(?:add|also|additionally)\s+(?:a\s+)?(?:query|search|question|angle)"
    r"\s*[:\-]?\s*(?P<value>.+)$",
    re.IGNORECASE,
)
_SEARCH_FOR = re.compile(
    r"\b(?:search\s+for|look\s+into|investigate|research|dig\s+into)"
    r"\s+(?P<value>.+)$",
    re.IGNORECASE,
)

#: "India only" -> "India". The qualifier is appended to pending queries, so
#: the trailing word would become a literal search term.
_TRAILING_ONLY = re.compile(r"\s+only\s*$", re.IGNORECASE)
_LEADING_TO = re.compile(r"^to\s+", re.IGNORECASE)


@dataclass(frozen=True)
class SteeringIntent:
    """Normalised instruction."""

    action: SteeringAction
    value: str = ""

    def to_dict(self) -> dict:
        return {"action": self.action.value, "value": self.value}


def _clean(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


def _strip_trailing(value: str) -> str:
    return value.strip().rstrip(_TRAILING).strip()


def _is_http_url(value: str) -> bool:
    if len(value) > 2048 or any(ch.isspace() for ch in value):
        return False
    parts = urlsplit(value)
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def normalise_instruction(text: str, *, max_chars: int = 2_000) -> str:
    """Validate and collapse an instruction. Raises on unusable input."""
    if not isinstance(text, str):
        raise ThreadValidationError(
            "instruction must be a string",
            details={"got": type(text).__name__})
    cleaned = _clean(text)
    if not cleaned:
        raise ThreadValidationError("instruction must not be empty")
    if len(cleaned) > max_chars:
        raise ThreadValidationError(
            f"instruction exceeds {max_chars} characters",
            details={"length": len(cleaned), "max": max_chars})
    return cleaned


def parse_instruction(text: str) -> SteeringIntent:
    """Map a phrase to an action.

    The order is deliberate: destructive and stopping intents are recognised
    before additive ones, so "stop adding sources" stops rather than adding.
    """
    cleaned = _clean(text)
    lowered = cleaned.lower()

    if _CANCEL.search(lowered):
        return SteeringIntent(SteeringAction.CANCEL, cleaned)
    if _PAUSE.search(lowered):
        return SteeringIntent(SteeringAction.PAUSE, cleaned)
    if _STOP.search(lowered):
        return SteeringIntent(SteeringAction.STOP, cleaned)

    match = _ADD_SOURCE.search(cleaned) or _SOURCE_URL.search(cleaned)
    if match:
        value = _strip_trailing(match.group("value"))
        if _is_http_url(value):
            return SteeringIntent(SteeringAction.ADD_SOURCE, value)
        # A bare URL anywhere in the instruction is still an explicit source.
        url = _URL.search(cleaned)
        if url:
            return SteeringIntent(
                SteeringAction.ADD_SOURCE, _strip_trailing(url.group(0)))

    match = _NARROW.search(cleaned)
    if match:
        value = _TRAILING_ONLY.sub("", match.group("value"))
        value = _LEADING_TO.sub("", value).strip()
        if value:
            return SteeringIntent(SteeringAction.NARROW, value)

    match = _ADD_QUERY.search(cleaned) or _SEARCH_FOR.search(cleaned)
    if match:
        value = _strip_trailing(match.group("value"))
        if value:
            return SteeringIntent(SteeringAction.ADD_QUERY, value)

    url = _URL.search(cleaned)
    if url:
        return SteeringIntent(
            SteeringAction.ADD_SOURCE, _strip_trailing(url.group(0)))

    return SteeringIntent(SteeringAction.NOTE, cleaned)


def parse_action(value: Optional[str], instruction: str) -> SteeringIntent:
    """Honour an explicitly supplied action, falling back to the parser.

    ``tasks/update`` and the REST API let a caller name the intent directly.
    That is useful for a UI with buttons, and it must still be validated rather
    than trusted: an explicit ``add_source`` without a usable URL is rejected.
    """
    if value:
        try:
            action = SteeringAction(str(value).strip().lower())
        except ValueError as exc:
            allowed = ", ".join(a.value for a in SteeringAction)
            raise ThreadValidationError(
                f"unsupported steering action '{value}'",
                details={"allowed": allowed}) from exc
        if action == SteeringAction.AUTO:
            return parse_instruction(instruction)
        cleaned = _clean(instruction)
        if action == SteeringAction.ADD_SOURCE:
            url = _URL.search(cleaned)
            candidate = _strip_trailing(url.group(0)) if url else cleaned
            if not _is_http_url(candidate):
                raise ThreadValidationError(
                    "add_source requires an http(s) URL",
                    details={"got": candidate[:200]})
            return SteeringIntent(action, candidate)
        if not cleaned:
            raise ThreadValidationError(
                f"{action.value} requires an instruction")
        return SteeringIntent(action, cleaned)
    return parse_instruction(instruction)


__all__ = [
    "SteeringIntent",
    "normalise_instruction",
    "parse_action",
    "parse_instruction",
]
