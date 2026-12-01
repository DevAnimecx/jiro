"""Deterministic text diffs with an optional semantic layer.

The default path has no model and no network: it normalises the page, compares
word tokens and returns a bounded unified diff. That is enough to detect a
one-word change, which is the acceptance bar.

Semantic similarity is opt-in. When ``watch.semantic`` is enabled *and*
``onnxruntime`` plus a local model are available, an ONNX embedder is used to
score how much the meaning moved even if the wording did. The import is lazy so
the base image stays small and the feature degrades to a Jaccard estimate.
"""

from __future__ import annotations

import difflib
import hashlib
import html
import math
import re
from dataclasses import dataclass
from typing import Any, Iterable, List, Optional, Sequence

_SCRIPT = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.I | re.S)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")
_WORD = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class DiffResult:
    changed: bool
    added_words: int
    removed_words: int
    unified: str
    similarity: float
    old_chars: int
    new_chars: int


def normalize_text(value: str) -> str:
    """Turn HTML or plain text into comparable, whitespace-stable text."""
    text = value or ""
    if "<" in text and ">" in text:
        text = _SCRIPT.sub(" ", text)
        text = _COMMENT.sub(" ", text)
        text = _TAG.sub(" ", text)
        text = html.unescape(text)
    return _WS.sub(" ", text).strip()


def canonical_hash(value: str) -> str:
    return hashlib.sha256(normalize_text(value).encode("utf-8")).hexdigest()


def word_tokens(value: str) -> List[str]:
    return _WORD.findall(normalize_text(value).lower())


def _unified(old: str, new: str, *, context: int = 2,
             max_chars: int = 4_000) -> str:
    lines = difflib.unified_diff(
        old.splitlines(), new.splitlines(),
        fromfile="before", tofile="after", n=context, lineterm="",
    )
    out = "\n".join(lines)
    if len(out) > max_chars:
        return out[:max_chars] + "\n... (truncated)"
    return out


def diff_text(old: str, new: str, *, max_chars: int = 4_000) -> DiffResult:
    """Word-level change counts plus a bounded line-level diff."""
    old_n = normalize_text(old)
    new_n = normalize_text(new)
    old_words = _WORD.findall(old_n.lower())
    new_words = _WORD.findall(new_n.lower())
    matcher = difflib.SequenceMatcher(None, old_words, new_words,
                                      autojunk=False)
    added = 0
    removed = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("insert", "replace"):
            added += j2 - j1
        if tag in ("delete", "replace"):
            removed += i2 - i1
    return DiffResult(
        changed=old_n != new_n,
        added_words=added,
        removed_words=removed,
        unified=_unified(old_n, new_n, max_chars=max_chars),
        similarity=round(matcher.ratio(), 4),
        old_chars=len(old_n),
        new_chars=len(new_n),
    )


def jaccard(old: str, new: str) -> float:
    left = set(_WORD.findall(normalize_text(old).lower()))
    right = set(_WORD.findall(normalize_text(new).lower()))
    if not left and not right:
        return 1.0
    union = left | right
    return round(len(left & right) / len(union), 4) if union else 1.0


def cosine(left: Sequence[float], right: Sequence[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(
        sum(b * b for b in right))
    return round(dot / norm, 4) if norm else 0.0


class OnnxEmbedder:
    """Minimal local ONNX text embedder.

    The model and tokenizer are supplied by the operator; nothing is
    downloaded. Raises a clear error when the optional dependencies are absent.
    """

    def __init__(self, model_path: str, tokenizer_path: Optional[str] = None):
        try:
            import onnxruntime  # type: ignore
            from tokenizers import Tokenizer  # type: ignore
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RuntimeError(
                "semantic watch needs onnxruntime and tokenizers: "
                "pip install 'jirosearch[semantic]'") from exc
        self._session = onnxruntime.InferenceSession(
            model_path, providers=["CPUExecutionProvider"])
        self._tokenizer = Tokenizer.from_file(
            tokenizer_path or model_path + ".tokenizer.json")
        self._input = self._session.get_inputs()[0].name

    def encode(self, text: str) -> List[float]:  # pragma: no cover - optional
        encoded = self._tokenizer.encode(normalize_text(text)[:8_000])
        ids = encoded.ids[:512] or [0]
        import numpy as np  # type: ignore

        outputs = self._session.run(
            None, {self._input: np.array([ids], dtype=np.int64)})
        vector = outputs[0][0]
        return [float(value) for value in vector]


def semantic_similarity(
    old: str, new: str, embedder: Any = None
) -> tuple[float, bool]:
    """Return ``(score, used_embeddings)``.

    The fallback is a token Jaccard score. It is labelled so a caller can tell
    an approximate number from a real embedding comparison.
    """
    if embedder is not None:
        try:
            return cosine(embedder.encode(old), embedder.encode(new)), True
        except Exception:
            pass
    return jaccard(old, new), False


def load_onnx_embedder(model_path: Optional[str]) -> Optional[OnnxEmbedder]:
    if not model_path:
        return None
    try:
        return OnnxEmbedder(model_path)
    except Exception:
        return None


def truncate(value: str, limit: int) -> str:
    if limit <= 0:
        return ""
    return value if len(value) <= limit else value[:limit]


def first_difference(old: str, new: str, *, limit: int = 240) -> str:
    """A short human summary of the first changed region."""
    old_words = normalize_text(old).split()
    new_words = normalize_text(new).split()
    matcher = difflib.SequenceMatcher(None, old_words, new_words,
                                      autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        removed = " ".join(old_words[i1:i2])
        added = " ".join(new_words[j1:j2])
        if removed and added:
            return truncate(f"- {removed} / + {added}", limit)
        if added:
            return truncate(f"+ {added}", limit)
        return truncate(f"- {removed}", limit)
    return ""


def iter_chunks(text: str, size: int = 4_000) -> Iterable[str]:
    for start in range(0, len(text), size):
        yield text[start:start + size]


__all__ = [
    "DiffResult",
    "OnnxEmbedder",
    "canonical_hash",
    "cosine",
    "diff_text",
    "first_difference",
    "iter_chunks",
    "jaccard",
    "load_onnx_embedder",
    "normalize_text",
    "semantic_similarity",
    "truncate",
    "word_tokens",
]
