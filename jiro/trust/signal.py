"""Trust signals derived from what sources actually said.

Four signals feed the posterior, and each one is visible to a caller:

* **accuracy** - cross-source agreement. A domain whose claims match the
  majority is more accurate than one that keeps disagreeing.
* **freshness** - how recent the material is, decayed over a 30-day half-life.
* **consistency** - the share of a domain's comparisons that did not
  contradict another source.
* **corroboration** - the share of comparisons that were agreements.

The comparison is intentionally lexical. It is not a truth oracle: two pages
can agree word-for-word and both be wrong. The result is evidence about
*agreement*, which is what a reputation system can honestly observe without a
ground-truth feed, an LLM, or a network call.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from jiro.log import get_logger
from jiro.memory.errors import MemoryValidationError
from jiro.memory.trust import normalise_domain

log = get_logger("jiro.trust.signal")

#: Minimum token overlap for two claims to be considered corroborating.
AGREEMENT_THRESHOLD = 0.5

#: A numeric clash inside otherwise-similar text is a contradiction.
CONTRADICTION_CONTEXT = 0.55

#: Freshness half-life. A 30-day-old page scores 0.5, a 60-day-old one 0.25.
FRESHNESS_HALF_LIFE_DAYS = 30.0

#: Quality at or above this is positive evidence; at or below the second
#: threshold it is negative evidence. Between them the domain is not recorded,
#: because "no strong signal" is not the same as "bad source".
GOOD_QUALITY = 0.55
BAD_QUALITY = 0.45

#: Auto-recorded evidence is deliberately bounded. One query cannot move a
#: domain far, and twenty good queries cannot saturate it at 1.0.
MIN_AUTO_WEIGHT = 0.2
MAX_AUTO_WEIGHT = 0.9

_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "have", "has", "had",
    "was", "were", "are", "been", "being", "its", "their", "they", "them",
    "will", "would", "could", "should", "than", "then", "there", "here",
    "into", "onto", "over", "under", "about", "after", "before", "between",
    "says", "said", "according", "report", "reports", "reported", "new",
    "news", "also", "more", "most", "some", "such", "but", "not", "you",
    "your", "our", "who", "what", "when", "where", "which", "while",
})

_WORD_RE = re.compile(r"[a-z0-9][a-z0-9.+-]*", re.IGNORECASE)
_NUMBER_RE = re.compile(
    r"([-+]?\d[\d,]*(?:\.\d+)?)\s*"
    r"(thousand|million|billion|bn|k|m|b)?",
    re.IGNORECASE,
)
_SCALES = {
    "k": 1e3, "thousand": 1e3,
    "m": 1e6, "million": 1e6,
    "b": 1e9, "bn": 1e9, "billion": 1e9,
}


@dataclass(frozen=True)
class SourceClaim:
    """One assertion from one domain, plus what is known about its age."""

    domain: str
    text: str
    url: str = ""
    age_days: Optional[float] = None
    published_at: Optional[float] = None
    topic: str = ""


@dataclass(frozen=True)
class Relation:
    """A pairwise relationship between two independent domains."""

    source: str
    target: str
    kind: str
    similarity: float
    topic: str = ""

    def to_dict(self) -> Dict[str, object]:
        return {
            "source": self.source,
            "target": self.target,
            "kind": self.kind,
            "similarity": round(self.similarity, 4),
            "topic": self.topic,
        }


@dataclass(frozen=True)
class DomainSignal:
    """The four signals for one domain, and the evidence behind them."""

    domain: str
    accuracy: float = 0.5
    freshness: float = 0.5
    consistency: float = 1.0
    corroboration: float = 0.5
    mentions: int = 0
    agreements: int = 0
    contradictions: int = 0

    @property
    def quality(self) -> float:
        return (
            0.55 * self.accuracy
            + 0.15 * self.freshness
            + 0.15 * self.consistency
            + 0.15 * self.corroboration
        )

    def outcome(self) -> Optional[str]:
        quality = self.quality
        if quality >= GOOD_QUALITY:
            return "good"
        if quality <= BAD_QUALITY:
            return "bad"
        return None

    @property
    def comparable(self) -> bool:
        """Whether an independent source was available to compare against."""
        return (self.agreements + self.contradictions) > 0

    @property
    def recordable(self) -> bool:
        """Whether this signal should move the posterior."""
        return self.comparable and self.outcome() is not None

    def weight(self) -> float:
        """Evidence weight for one observation, bounded for calibration."""
        if self.outcome() == "bad":
            raw = (
                0.25
                + 0.5 * (1.0 - self.quality)
                + 0.1 * min(self.contradictions, 3)
            )
        else:
            raw = (
                0.25
                + 0.5 * self.quality
                + 0.05 * min(self.agreements, 3)
            )
        return max(MIN_AUTO_WEIGHT, min(raw, MAX_AUTO_WEIGHT))

    def to_dict(self) -> Dict[str, object]:
        return {
            "domain": self.domain,
            "accuracy": round(self.accuracy, 4),
            "freshness": round(self.freshness, 4),
            "consistency": round(self.consistency, 4),
            "corroboration": round(self.corroboration, 4),
            "quality": round(self.quality, 4),
            "outcome": self.outcome(),
            "weight": round(self.weight(), 4),
            "mentions": self.mentions,
            "agreements": self.agreements,
            "contradictions": self.contradictions,
            "comparable": self.comparable,
        }


@dataclass(frozen=True)
class SignalReport:
    signals: Dict[str, DomainSignal]
    relations: List[Relation]
    unknown: List[str]

    @property
    def recorded(self) -> int:
        """How many domains had enough evidence to move the posterior."""
        return sum(
            1 for signal in self.signals.values() if signal.recordable)

    def to_dict(self) -> Dict[str, object]:
        return {
            "signals": {
                domain: signal.to_dict()
                for domain, signal in sorted(self.signals.items())
            },
            "relations": [relation.to_dict() for relation in self.relations],
            "skipped": list(self.unknown),
        }


def _tokens(text: str) -> set[str]:
    return {
        word.lower()
        for word in _WORD_RE.findall(text or "")
        if len(word) >= 3 and word.lower() not in _STOPWORDS
    }


def _numbers(text: str) -> List[float]:
    values: List[float] = []
    for match in _NUMBER_RE.finditer(text or ""):
        raw = match.group(1).replace(",", "")
        try:
            value = float(raw)
        except ValueError:
            continue
        unit = (match.group(2) or "").lower()
        values.append(value * _SCALES.get(unit, 1.0))
    return values


def _numbers_disagree(left: Iterable[float], right: Iterable[float]) -> bool:
    a = list(left)
    b = list(right)
    if not a or not b:
        return False

    def matched(value: float, pool: List[float]) -> bool:
        return any(
            abs(value - other) / max(abs(value), abs(other), 1.0) <= 0.01
            for other in pool
        )

    # Disagreement means at least one number has no counterpart on the other
    # side. Sharing a year is not enough: "$4.2B in 2026" and "$2.1B in 2026"
    # disagree about the amount.
    return (
        any(not matched(value, b) for value in a)
        or any(not matched(value, a) for value in b)
    )


def _similarity(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def _freshness(claim: SourceClaim, now: float) -> float:
    age: Optional[float] = claim.age_days
    if age is None and claim.published_at is not None:
        age = max(0.0, (now - float(claim.published_at)) / 86400.0)
    if age is None:
        return 0.5
    age = max(0.0, float(age))
    return max(0.02, min(1.0, math.exp(
        -math.log(2.0) * age / FRESHNESS_HALF_LIFE_DAYS)))


def _compare(left: SourceClaim, right: SourceClaim) -> Optional[Tuple[str, float]]:
    """Return ``(kind, similarity)`` for a pair, or ``None`` if unrelated."""
    left_tokens = _tokens(left.text)
    right_tokens = _tokens(right.text)
    similarity = _similarity(left_tokens, right_tokens)
    if similarity < AGREEMENT_THRESHOLD:
        return None
    if (
        similarity >= CONTRADICTION_CONTEXT
        and _numbers_disagree(_numbers(left.text), _numbers(right.text))
    ):
        return "contradicts", similarity
    return "corroborates", similarity


def derive_signals(
    claims: Iterable[SourceClaim],
    *,
    now: Optional[float] = None,
    topic: str = "",
) -> SignalReport:
    """Compare claims across independent domains and derive the four signals.

    Claims from the same domain are never compared with each other: a domain
    repeating itself is not corroboration.
    """
    observed = time.time() if now is None else float(now)
    prepared: List[SourceClaim] = []
    unknown: List[str] = []
    for claim in claims:
        text = (claim.text or "").strip()
        if not text:
            continue
        try:
            domain = normalise_domain(claim.domain or claim.url)
        except MemoryValidationError:
            unknown.append(str(claim.domain or claim.url or "<empty>"))
            continue
        prepared.append(SourceClaim(
            domain=domain,
            text=text,
            url=claim.url,
            age_days=claim.age_days,
            published_at=claim.published_at,
            topic=claim.topic or topic,
        ))

    # Keep the strongest relation per unordered domain pair. A contradiction
    # outranks a corroboration: one flat denial is more informative than
    # several pages agreeing on the phrasing.
    pair_relations: Dict[Tuple[str, str], Relation] = {}
    for index, left in enumerate(prepared):
        for right in prepared[index + 1:]:
            if left.domain == right.domain:
                continue
            compared = _compare(left, right)
            if compared is None:
                continue
            kind, similarity = compared
            key = tuple(sorted((left.domain, right.domain)))
            current = pair_relations.get(key)
            if (
                current is None
                or (kind == "contradicts" and current.kind != "contradicts")
                or (
                    kind == current.kind
                    and similarity > current.similarity
                )
            ):
                pair_relations[key] = Relation(
                    source=key[0],
                    target=key[1],
                    kind=kind,
                    similarity=round(similarity, 4),
                    topic=left.topic or right.topic or topic,
                )

    signals: Dict[str, DomainSignal] = {}
    for claim in prepared:
        current = signals.get(claim.domain)
        freshness = _freshness(claim, observed)
        if current is None:
            signals[claim.domain] = DomainSignal(
                domain=claim.domain,
                freshness=freshness,
                mentions=1,
            )
        else:
            mentions = current.mentions + 1
            # Running mean of the claim-level freshness values.
            averaged = (
                current.freshness * current.mentions + freshness
            ) / mentions
            signals[claim.domain] = DomainSignal(
                domain=claim.domain,
                freshness=averaged,
                mentions=mentions,
            )

    agreements: Dict[str, int] = {domain: 0 for domain in signals}
    contradictions: Dict[str, int] = {domain: 0 for domain in signals}
    relations = list(pair_relations.values())
    for relation in relations:
        for domain in (relation.source, relation.target):
            if relation.kind == "corroborates":
                agreements[domain] = agreements.get(domain, 0) + 1
            else:
                contradictions[domain] = contradictions.get(domain, 0) + 1

    resolved: Dict[str, DomainSignal] = {}
    for domain, signal in signals.items():
        agreed = agreements.get(domain, 0)
        denied = contradictions.get(domain, 0)
        comparisons = agreed + denied
        if comparisons:
            accuracy = agreed / comparisons
            consistency = 1.0 - (denied / comparisons)
            corroboration = agreed / comparisons
        else:
            accuracy = 0.5
            consistency = 1.0
            corroboration = 0.5
        resolved[domain] = DomainSignal(
            domain=domain,
            accuracy=accuracy,
            freshness=signal.freshness,
            consistency=consistency,
            corroboration=corroboration,
            mentions=signal.mentions,
            agreements=agreed,
            contradictions=denied,
        )

    return SignalReport(
        signals=resolved,
        relations=sorted(
            relations, key=lambda item: (item.source, item.target, item.kind)),
        unknown=unknown,
    )


__all__ = [
    "AGREEMENT_THRESHOLD",
    "BAD_QUALITY",
    "CONTRADICTION_CONTEXT",
    "DomainSignal",
    "FRESHNESS_HALF_LIFE_DAYS",
    "GOOD_QUALITY",
    "Relation",
    "SignalReport",
    "SourceClaim",
    "derive_signals",
]
