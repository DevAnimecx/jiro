"""Claim extraction and quote-grounded support matching.

The verifier is deterministic and offline: every claim is scored against the
exact source text that was read (fetched page content, snippet fallback, or a
private collection document). A claim either gets a receipt pointing at an
exact quote span or is explicitly marked ``unsupported``.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .util import clamp

_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:[-'][A-Za-z0-9]+)*")
_CITATION_RE = re.compile(r"\[(\d+)\]")
_BULLET_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?%?")
_NEGATIONS = {"not", "no", "never", "without", "none", "cannot", "can't", "doesn't", "isn't", "won't"}

STOPWORDS = frozenset({
    "a", "an", "the", "and", "or", "but", "if", "then", "than", "so", "of",
    "to", "in", "on", "at", "by", "for", "from", "with", "as", "is", "are",
    "was", "were", "be", "been", "being", "it", "its", "this", "that", "these",
    "those", "we", "you", "they", "he", "she", "i", "our", "their", "his",
    "her", "there", "here", "which", "who", "whom", "whose", "what", "when",
    "where", "why", "how", "into", "about", "over", "after", "before", "also",
    "such", "can", "could", "would", "should", "may", "might", "will", "just",
    "very", "more", "most", "some", "any", "all", "each", "other", "only",
})

_BOILERPLATE_PATTERNS = (
    re.compile(r"^here is what the available sources say", re.I),
    re.compile(r"heuristic answer generated without an llm", re.I),
    re.compile(r"^sources\s*:?$", re.I),
    re.compile(r"^configure `?llm\.api_key`?", re.I),
)


def _token_spans(text: str) -> List[Tuple[str, int, int]]:
    return [(m.group(0).lower(), m.start(), m.end()) for m in _TOKEN_RE.finditer(text or "")]


def _is_meaningful(token: str) -> bool:
    return token not in STOPWORDS and (len(token) > 1 or token.isdigit())


def meaningful_tokens(text: str) -> List[str]:
    return [t for t in (m.group(0).lower() for m in _TOKEN_RE.finditer(text or ""))
            if _is_meaningful(t)]


def strip_markup(text: str) -> str:
    cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", text or "")
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", cleaned)
    cleaned = re.sub(r"^\s*#+\s*", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def split_claims(answer: str, *, max_claims: int = 60) -> List[Dict[str, Any]]:
    """Split a synthesized answer into atomic claim sentences.

    Bullets, headings and the extractive fallback boilerplate are handled so
    each returned claim is a usable, self-contained assertion.
    """
    claims: List[Dict[str, Any]] = []
    text = (answer or "").replace("\r\n", "\n").replace("\r", "\n")
    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        if any(p.search(line) for p in _BOILERPLATE_PATTERNS):
            continue
        if re.fullmatch(r"\(?Heuristic answer generated.*\)?", line, re.I):
            continue
        line = _BULLET_RE.sub("", line).strip()
        if line.startswith("#"):
            line = line.lstrip("#").strip()
            if not line:
                continue
        # Split sentences while keeping citation markers and abbreviations
        # reasonably intact. Decimals (3.14) are protected by requiring a
        # following capital/number/quote/bracket.
        parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9“\"'(\[])", line)
        for part in parts:
            raw = part.strip()
            if not raw:
                continue
            citations = [int(n) - 1 for n in _CITATION_RE.findall(raw)]
            display = re.sub(r"\s+", " ", _CITATION_RE.sub("", raw)).strip()
            display = strip_markup(display).strip(" *`")
            display = re.sub(r"\s+([.,;:!?])", r"\1", display)
            if len(display) < 3 or not any(ch.isalnum() for ch in display):
                continue
            if not meaningful_tokens(display):
                continue
            claims.append({
                "raw": raw,
                "text": display,
                "cited_indices": sorted(set(citations)),
            })
            if len(claims) >= max_claims:
                return claims
    return claims


def longest_contiguous_run(claim_tokens: Sequence[str],
                           source_tokens: Sequence[str]) -> Tuple[int, int, int]:
    """Return (length, source_start_idx, source_end_idx) of the longest run.

    Finds the longest contiguous sequence of claim tokens that appears
    contiguously in the source token stream.
    """
    if not claim_tokens or not source_tokens:
        return 0, -1, -1
    positions: Dict[str, List[int]] = {}
    for idx, tok in enumerate(source_tokens):
        positions.setdefault(tok, []).append(idx)
    best_len, best_s, best_e = 0, -1, -1
    for i in range(len(claim_tokens)):
        first = claim_tokens[i]
        for start in positions.get(first, ()):  # try every alignment
            length = 1
            while (i + length < len(claim_tokens)
                   and start + length < len(source_tokens)
                   and claim_tokens[i + length] == source_tokens[start + length]):
                length += 1
            if length > best_len:
                best_len, best_s, best_e = length, start, start + length
    return best_len, best_s, best_e


def _expand_to_sentence(source_text: str, start: int, end: int,
                        max_extra: int = 220) -> Tuple[int, int]:
    """Grow a token span to its surrounding sentence (bounded) for readable quotes."""
    text = source_text
    n = len(text)
    left_limit = max(0, start - max_extra)
    # Left: after the previous sentence terminator or blank-line/line break.
    left = start
    while left > left_limit:
        ch = text[left - 1]
        if ch in ".!?\n":
            # Skip leading whitespace of the sentence.
            break
        left -= 1
    while left < start and text[left] in " \t\r\n\"'([-*•":
        left += 1
    right_limit = min(n, end + max_extra)
    right = end
    while right < right_limit:
        ch = text[right]
        right += 1
        if ch in ".!?":
            # Include following closing quotes/brackets.
            while right < n and text[right] in "\"')]}":
                right += 1
            break
        if ch == "\n":
            break
    return left, right


def _best_window_for_source(claim_tokens: List[str], source_text: str,
                            min_run: int = 2) -> Dict[str, Any]:
    spans = _token_spans(source_text)
    if not spans:
        return {"overlap": 0.0, "run": 0, "quote": "", "start": 0, "end": 0}
    source_tokens = [t for t, _, _ in spans]
    claim_set = set(claim_tokens)
    source_set = set(source_tokens)
    overlap = (len(claim_set & source_set) / len(claim_set)) if claim_set else 0.0
    run_len, s_idx, e_idx = longest_contiguous_run(claim_tokens, source_tokens)
    if run_len < min_run or s_idx < 0:
        return {"overlap": overlap, "run": run_len, "quote": "", "start": 0, "end": 0}
    match_start = spans[s_idx][1]
    match_end = spans[e_idx - 1][2]
    start_char, end_char = _expand_to_sentence(source_text, match_start, match_end)
    # Trim leading/trailing whitespace while keeping exact offsets.
    raw = source_text[start_char:end_char]
    leading = len(raw) - len(raw.lstrip())
    trailing = len(raw) - len(raw.rstrip())
    start_char += leading
    end_char -= trailing
    quote = source_text[start_char:end_char]
    return {
        "overlap": overlap,
        "run": run_len,
        "quote": quote,
        "start": start_char,
        "end": end_char,
    }


def _numbers(text: str) -> set:
    return set(_NUMBER_RE.findall(text or ""))


def _negated(text: str) -> bool:
    toks = {t for t in (m.group(0).lower() for m in _TOKEN_RE.finditer(text or ""))}
    return bool(toks & _NEGATIONS)


def _conflict_flags(claim_text: str, chosen: Optional[Dict[str, Any]],
                    candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Detect simple numeric / negation disagreements in other sources."""
    if not chosen:
        return []
    conflicts: List[Dict[str, Any]] = []
    chosen_url = chosen.get("url", "")
    claim_nums = _numbers(claim_text)
    chosen_quote = chosen.get("quote", "")
    chosen_neg = _negated(claim_text) or _negated(chosen_quote)
    for cand in candidates:
        if cand is chosen:
            continue
        if not cand.get("quote") or cand.get("overlap", 0.0) < 0.45:
            continue
        url = cand.get("url", "")
        if url and url == chosen_url:
            continue
        quote = cand.get("quote", "")
        other_nums = _numbers(quote) - _numbers(chosen_quote)
        kind = ""
        detail = ""
        # A numeric disagreement requires the claim itself to assert a figure;
        # an unrelated number elsewhere in a related source (e.g. a year in an
        # extra clause) is not a contradiction of a number-free claim.
        if other_nums and chosen_quote and claim_nums:
            extra = sorted(other_nums - claim_nums)
            if extra:
                kind = "numeric"
                detail = f"Conflicting figure(s) {', '.join(extra[:4])} in another source"
        if not kind:
            other_neg = _negated(quote)
            if chosen_neg != other_neg and cand.get("overlap", 0.0) >= 0.6:
                kind = "negation"
                detail = "Another source negates or lacks the negation in the claim"
        if kind:
            conflicts.append({
                "url": url,
                "title": cand.get("title", ""),
                "quote": quote[:300],
                "kind": kind,
                "detail": detail,
                "snapshot_hash": cand.get("snapshot_hash", ""),
            })
    return conflicts[:3]


def evaluate_claim(claim: Dict[str, Any], sources: List[Dict[str, Any]],
                   *, min_run: int = 2) -> Dict[str, Any]:
    """Evaluate one claim against normalized sources.

    Returns the claim record used inside an evidence packet:
    ``{text, status, confidence, receipt, flags}`` where status is one of
    ``verified | partial | unsupported``.
    """
    text = claim["text"]
    cited = list(claim.get("cited_indices") or [])
    claim_tokens = meaningful_tokens(text)
    if not claim_tokens:
        return {
            "text": text, "status": "unsupported", "confidence": 0.0,
            "receipt": None, "flags": ["no_checkable_tokens"],
        }

    candidates: List[Dict[str, Any]] = []
    for src in sources:
        content = (src.get("content") or "").strip()
        snippet = (src.get("snippet") or "").strip()
        fetched = bool(src.get("fetched"))
        # Search fetched content first, then the snippet (if different).
        fields: List[Tuple[str, bool]] = []
        if content:
            fields.append((content, fetched))
        if snippet and snippet != content:
            fields.append((snippet, False if content else fetched))
        for field_text, field_fetched in fields:
            window = _best_window_for_source(claim_tokens, field_text, min_run=min_run)
            if not window["quote"]:
                continue
            unique_claim = max(1, len(set(claim_tokens)))
            run_cov = min(1.0, window["run"] / unique_claim)
            confidence = clamp(0.62 * window["overlap"] + 0.38 * run_cov, 0.0, 1.0)
            if src.get("index") in cited:
                confidence = clamp(confidence + 0.06)
            candidates.append({
                **src,
                "field": "content" if field_text == content else "snippet",
                "field_text": field_text,
                "fetched_field": field_fetched,
                "overlap": window["overlap"],
                "run": window["run"],
                "quote": window["quote"],
                "quote_start": window["start"],
                "quote_end": window["end"],
                "confidence": round(confidence, 4),
            })

    if not candidates:
        return {
            "text": text, "status": "unsupported", "confidence": 0.0,
            "receipt": None, "flags": ["no_supporting_quote"],
        }

    # Prefer fetched evidence, then overlap/confidence, then cited sources.
    candidates.sort(key=lambda c: (
        c["fetched_field"], c["confidence"], c["overlap"], c["run"],
        c["index"] in cited,
    ), reverse=True)
    chosen = candidates[0]
    unique_claim = max(1, len(set(claim_tokens)))
    qualifies_verified = (
        chosen["fetched_field"]
        and chosen["overlap"] >= 0.60
        and chosen["run"] >= min(min_run, unique_claim)
    )
    qualifies_partial = chosen["overlap"] >= 0.40 and chosen["run"] >= min_run
    if qualifies_verified:
        status = "verified"
        confidence = clamp(0.60 + 0.39 * chosen["confidence"], 0.0, 0.99)
    elif qualifies_partial:
        status = "partial"
        confidence = clamp(0.30 + 0.39 * chosen["confidence"], 0.0, 0.79)
    else:
        return {
            "text": text, "status": "unsupported", "confidence": round(
                clamp(0.2 * chosen["overlap"]), 4),
            "receipt": None, "flags": ["weak_match"],
        }

    conflicts = _conflict_flags(text, chosen, candidates)
    flags: List[str] = []
    if conflicts:
        kinds = sorted({c["kind"] for c in conflicts})
        flags.extend(f"conflict:{k}" for k in kinds)
        if status == "verified":
            status = "partial"
    if chosen["field"] == "snippet" and not chosen["fetched_field"]:
        flags.append("snippet_only")

    receipt = {
        "id": "",  # assigned by the packet builder
        "url": chosen.get("url", ""),
        "title": chosen.get("title", ""),
        "source_label": chosen.get("label", "web"),
        "source_type": chosen.get("source_type", "web"),
        "collection_id": chosen.get("collection_id", ""),
        "document_id": chosen.get("document_id", ""),
        "quote": chosen["quote"],
        "quote_start": chosen["quote_start"],
        "quote_end": chosen["quote_end"],
        "snapshot_hash": chosen.get("snapshot_hash", ""),
        "fetched": bool(chosen["fetched_field"]),
        "fetched_at": chosen.get("fetched_at"),
        "engine_requested": chosen.get("engine_requested", ""),
        "engine_served": chosen.get("engine_served", ""),
        "disagreements": conflicts,
    }
    return {
        "text": text, "status": status,
        "confidence": round(confidence, 4),
        "receipt": receipt, "flags": flags,
    }
