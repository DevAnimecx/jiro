"""Optional embedding provider adapter.

The core memory system never requires this module. Retrieval works fully
without it, using deterministic lexical ranking. When a provider *is* enabled,
this adapter is used to narrow candidates and to add a similarity signal.

Two traps this module exists to avoid
--------------------------------------

**The zero-vector trap.** :func:`jiro.search.embeddings.embed_texts` returns an
all-zero vector when ``sentence-transformers`` is not installed, rather than
raising. ``sentence-transformers`` is *not* a declared dependency of this
project, so on a default install that is exactly what happens. A cosine against
zero vectors is 0.0 for everything, which would silently degrade semantic
retrieval to "returns nothing" while reporting success.
:func:`_reject_degenerate` detects that case and refuses to use the vector.

**The mixed-space trap.** Vectors from different models do not share a vector
space. Every stored vector records its model and dimension, and
:meth:`EmbeddingAdapter.compatible` refuses to compare against a stored set
produced by a different model. A model change re-indexes rather than
silently mixing.
"""

from __future__ import annotations

import abc
import asyncio
import hashlib
import importlib.util
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from jiro.log import get_logger
from jiro.memory.errors import MemoryProviderError

log = get_logger("jiro.memory.embeddings")

#: A vector whose L2 norm is below this is treated as degenerate. A real
#: embedding from any current model has a norm well above 1.
MIN_VECTOR_NORM = 1e-6

#: Default ONNX model location. The file is deliberately not bundled: the
#: Docker image stays small and a bare install still works via the hash backend.
DEFAULT_ONNX_MODEL = "~/.jiro/models/all-MiniLM-L6-v2.onnx"


@dataclass(frozen=True)
class EmbeddingResult:
    """A single embedding plus the identity needed to interpret it."""

    vector: List[float]
    model: str
    dimensions: int

    def is_degenerate(self) -> bool:
        norm = math.sqrt(sum(x * x for x in self.vector))
        return norm < MIN_VECTOR_NORM


class EmbeddingProvider(abc.ABC):
    """A source of text vectors.

    Implementations must be explicit about model identity. A provider that
    cannot name its model cannot be used safely here.
    """

    @property
    @abc.abstractmethod
    def model_id(self) -> str:
        """Stable identity of the embedding model. Compared, never mixed."""

    @property
    @abc.abstractmethod
    def dimensions(self) -> int:
        """Vector width produced by this model."""

    @abc.abstractmethod
    async def embed(self, texts: Sequence[str]) -> List[EmbeddingResult]:
        """Embed a batch. Must raise rather than return degenerate vectors."""


@dataclass
class ProviderHealth:
    """Rolling availability, so a persistent provider failure is visible."""

    available: bool = True
    consecutive_failures: int = 0
    last_error: Optional[str] = None
    last_success_at: Optional[float] = None
    disabled_reason: Optional[str] = None

    def record_success(self) -> None:
        self.available = True
        self.consecutive_failures = 0
        self.last_error = None
        self.last_success_at = time.time()

    def record_failure(self, error: str, *, disable_after: int = 3) -> None:
        self.consecutive_failures += 1
        self.last_error = error[:500]
        if self.consecutive_failures >= disable_after:
            self.available = False
            self.disabled_reason = (
                f"disabled after {self.consecutive_failures} consecutive "
                f"failures: {error[:200]}"
            )


class LocalEmbeddingProvider(EmbeddingProvider):
    """Adapter over the project's existing :mod:`jiro.search.embeddings`.

    Reuses an existing local model rather than adding a dependency. Validates
    the returned vectors and refuses the documented zero-vector fallback.
    """

    def __init__(self, model_name: Optional[str] = None, *, dimensions: int = 384) -> None:
        self._model_name = model_name or None
        self._dimensions = dimensions
        self.health = ProviderHealth()

    @property
    def model_id(self) -> str:
        from jiro.search.embeddings import _MODEL_NAME

        return self._model_name or _MODEL_NAME

    @property
    def dimensions(self) -> int:
        return self._dimensions

    async def embed(self, texts: Sequence[str]) -> List[EmbeddingResult]:
        if not texts:
            return []
        try:
            from jiro.search.embeddings import embed_texts
        except ImportError as exc:  # pragma: no cover - module is part of the package
            raise MemoryProviderError(
                "embedding module unavailable") from exc

        try:
            vectors = await embed_texts(list(texts), self._model_name)
        except Exception as exc:
            self.health.record_failure(str(exc))
            raise MemoryProviderError(f"embedding failed: {exc}") from exc

        results: List[EmbeddingResult] = []
        for raw in vectors:
            vector = [float(x) for x in raw]
            result = EmbeddingResult(
                vector=vector,
                model=self.model_id,
                dimensions=len(vector),
            )
            if result.is_degenerate():
                # Almost certainly the ImportError fallback in embeddings.py.
                self.health.record_failure("provider returned a degenerate vector")
                raise MemoryProviderError(
                    "embedding provider returned a zero vector, which means the "
                    "model is not installed; install the 'recipes' extra or "
                    "disable memory.embedding"
                )
            results.append(result)

        if results and results[0].dimensions != self._dimensions:
            self.health.record_failure(
                f"dimension mismatch: expected {self._dimensions}, "
                f"got {results[0].dimensions}")
            raise MemoryProviderError(
                f"embedding dimension mismatch: expected {self._dimensions}, "
                f"got {results[0].dimensions}"
            )

        self.health.record_success()
        return results


class HashingEmbeddingProvider(EmbeddingProvider):
    """Deterministic, dependency-free local embedder.

    Signed feature hashing over word unigrams and bigrams. This is **not** a
    semantic model: it is a stable lexical vector that keeps the vector path
    usable on a bare offline install. The model id records that fact, so these
    vectors are never compared with vectors from a real model.
    """

    MODEL_ID = "jiro-hash-v1"

    def __init__(self, *, dimensions: int = 384) -> None:
        if dimensions < 8:
            raise MemoryProviderError("hash embedding needs at least 8 dimensions")
        self._dimensions = dimensions

    @property
    def model_id(self) -> str:
        return self.MODEL_ID

    @property
    def dimensions(self) -> int:
        return self._dimensions

    async def embed(self, texts: Sequence[str]) -> List[EmbeddingResult]:
        from jiro.memory.validation import normalise_text

        results: List[EmbeddingResult] = []
        for text in texts:
            vector = [0.0] * self._dimensions
            tokens = normalise_text(text).split()
            for token in tokens:
                self._add(vector, token, 1.0)
            for left, right in zip(tokens, tokens[1:]):
                self._add(vector, f"{left}_{right}", 0.5)
            norm = math.sqrt(sum(value * value for value in vector))
            if norm < MIN_VECTOR_NORM:
                raise MemoryProviderError(
                    "hash embedding produced a zero vector; the text has no "
                    "indexable tokens"
                )
            results.append(EmbeddingResult(
                vector=[value / norm for value in vector],
                model=self.MODEL_ID,
                dimensions=self._dimensions,
            ))
        return results

    def _add(self, vector: List[float], feature: str, weight: float) -> None:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        index = int.from_bytes(digest[:4], "big") % self._dimensions
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[index] += sign * weight


class OnnxEmbeddingProvider(EmbeddingProvider):
    """Local ONNX MiniLM embeddings. No API calls, no network access.

    Loads ``all-MiniLM-L6-v2.onnx`` (about 22MB) plus its ``tokenizer.json``
    once, then runs mean-pooled inference in a worker thread so the event loop
    is not blocked. Missing runtime or model files are reported as a provider
    error; the adapter then falls back to lexical retrieval.
    """

    def __init__(
        self, model_path: Optional[str] = None, *,
        tokenizer_path: Optional[str] = None, dimensions: int = 384,
    ) -> None:
        self._model_path = Path(
            model_path or DEFAULT_ONNX_MODEL).expanduser()
        self._tokenizer_path = Path(
            tokenizer_path).expanduser() if tokenizer_path else (
                self._model_path.with_name("tokenizer.json"))
        self._dimensions = dimensions
        self._session: Any = None
        self._tokenizer: Any = None
        self._lock = asyncio.Lock()

    @property
    def model_id(self) -> str:
        return f"onnx:{self._model_path.name}"

    @property
    def dimensions(self) -> int:
        return self._dimensions

    @classmethod
    def available(cls, model_path: Optional[str] = None) -> bool:
        path = Path(model_path or DEFAULT_ONNX_MODEL).expanduser()
        if importlib.util.find_spec("onnxruntime") is None:
            return False
        if importlib.util.find_spec("tokenizers") is None:
            return False
        return path.is_file() and path.with_name("tokenizer.json").is_file()

    async def embed(self, texts: Sequence[str]) -> List[EmbeddingResult]:
        if not texts:
            return []
        await self._ensure_loaded()
        vectors = await asyncio.to_thread(self._embed_sync, list(texts))
        results: List[EmbeddingResult] = []
        for vector in vectors:
            result = EmbeddingResult(
                vector=vector, model=self.model_id, dimensions=len(vector))
            if result.is_degenerate():
                raise MemoryProviderError(
                    "ONNX model returned a degenerate vector")
            results.append(result)
        return results

    async def _ensure_loaded(self) -> None:
        if self._session is not None:
            return
        async with self._lock:
            if self._session is not None:
                return
            if not self._model_path.is_file():
                raise MemoryProviderError(
                    f"ONNX model not found at {self._model_path}; download "
                    "all-MiniLM-L6-v2.onnx or use embedding.backend: hash")
            if not self._tokenizer_path.is_file():
                raise MemoryProviderError(
                    f"tokenizer.json not found at {self._tokenizer_path}")
            try:
                import onnxruntime  # type: ignore
                from tokenizers import Tokenizer  # type: ignore

                session = onnxruntime.InferenceSession(
                    str(self._model_path),
                    providers=["CPUExecutionProvider"],
                )
                tokenizer = Tokenizer.from_file(str(self._tokenizer_path))
                tokenizer.enable_truncation(max_length=256)
                tokenizer.enable_padding()
            except Exception as exc:
                raise MemoryProviderError(
                    f"could not load ONNX embedding model: {exc}") from exc
            self._session = session
            self._tokenizer = tokenizer

    def _embed_sync(self, texts: List[str]) -> List[List[float]]:
        encodings = self._tokenizer.encode_batch(texts)
        input_ids = [e.ids for e in encodings]
        attention = [e.attention_mask for e in encodings]
        type_ids = [e.type_ids for e in encodings]
        feeds = {
            "input_ids": input_ids,
            "attention_mask": attention,
            "token_type_ids": type_ids,
        }
        names = {item.name for item in self._session.get_inputs()}
        feeds = {key: value for key, value in feeds.items() if key in names}
        outputs = self._session.run(None, feeds)
        hidden = outputs[0]
        return [self._pool(hidden[i], attention[i]) for i in range(len(texts))]

    def _pool(self, hidden: Any, mask: List[int]) -> List[float]:
        # A 2D output is already a sentence embedding; a 3D output is
        # token-level and needs mean pooling over the attention mask.
        if hasattr(hidden, "ndim") and hidden.ndim == 2:
            vector = [float(x) for x in hidden]
        else:
            total = [0.0] * len(hidden[0])
            used = 0
            for row, keep in zip(hidden, mask):
                if not keep:
                    continue
                used += 1
                for index, value in enumerate(row):
                    total[index] += float(value)
            if used == 0:
                raise MemoryProviderError("ONNX tokenizer produced an empty sequence")
            vector = [value / used for value in total]
        norm = math.sqrt(sum(value * value for value in vector))
        if norm < MIN_VECTOR_NORM:
            raise MemoryProviderError("ONNX model returned a zero vector")
        return [value / norm for value in vector]


@dataclass
class EmbeddingAdapter:
    """Thin wrapper adding batching, caching and failure tolerance.

    Vectorisation is never performed inside the memory write path. Doing so
    would make core memory writes depend on provider latency, which is exactly
    the coupling that makes a system fragile when the provider is down.
    """

    provider: Optional[EmbeddingProvider] = None
    batch_size: int = 32
    cache: Dict[str, List[float]] = field(default_factory=dict)
    cache_limit: int = 2048
    enabled: bool = True
    health: ProviderHealth = field(default_factory=ProviderHealth)

    @property
    def model_id(self) -> Optional[str]:
        return self.provider.model_id if self.provider else None

    @property
    def dimensions(self) -> Optional[int]:
        return self.provider.dimensions if self.provider else None

    def available(self) -> bool:
        """Whether a vector operation should be attempted at all."""
        return bool(self.enabled and self.provider is not None and self.health.available)

    def compatible(self, *, model: Optional[str], dimensions: Optional[int]) -> bool:
        """Whether stored vectors can be compared with ours.

        A mismatch on either model identity or dimension means the vectors live
        in different spaces. Comparing them anyway would produce meaningless
        scores, so the caller must fall back to lexical.
        """
        if not self.available():
            return False
        if self.model_id is None or model != self.model_id:
            return False
        if dimensions is not None and dimensions != self.dimensions:
            return False
        return True

    async def embed(self, texts: Sequence[str]) -> List[EmbeddingResult]:
        """Embed a batch, honouring the cache and never raising to the caller."""
        if not self.available():
            return []
        pending: List[str] = []
        pending_index: Dict[str, int] = {}
        for text in texts:
            if text in self.cache:
                continue
            if text not in pending_index:
                pending_index[text] = len(pending)
                pending.append(text)

        if pending:
            try:
                for offset in range(0, len(pending), self.batch_size):
                    chunk = pending[offset:offset + self.batch_size]
                    for text, result in zip(
                        chunk, await self.provider.embed(chunk)
                    ):
                        self.cache[text] = result.vector
                    self._trim_cache()
            except MemoryProviderError as exc:
                self.health.record_failure(str(exc))
                log.warning("embedding provider unavailable", extra={
                    "error": str(exc)[:200],
                    "fallback": "lexical",
                })
                return []

        results: List[EmbeddingResult] = []
        for text in texts:
            vector = self.cache.get(text)
            if vector is None:
                return []
            results.append(EmbeddingResult(
                vector=vector,
                model=self.provider.model_id,  # type: ignore[union-attr]
                dimensions=len(vector),
            ))
        return results

    async def embed_one(self, text: str) -> Optional[EmbeddingResult]:
        results = await self.embed([text])
        return results[0] if results else None

    def _trim_cache(self) -> None:
        if len(self.cache) <= self.cache_limit:
            return
        # Plain truncation: this cache is an accelerator, and eviction order
        # does not affect correctness.
        for key in list(self.cache)[: len(self.cache) - self.cache_limit]:
            self.cache.pop(key, None)

    def invalidate(self) -> None:
        self.cache.clear()


def cosine(left: Sequence[float], right: Sequence[float]) -> float:
    """Cosine similarity. Returns 0.0 for empty or length-mismatched vectors.

    Length mismatch returns 0.0 rather than raising: a mixed-space vector must
    degrade to "no signal", never to a crash or a misleading score.
    """
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = 0.0
    left_norm = 0.0
    right_norm = 0.0
    for a, b in zip(left, right):
        dot += a * b
        left_norm += a * a
        right_norm += b * b
    if left_norm < MIN_VECTOR_NORM or right_norm < MIN_VECTOR_NORM:
        return 0.0
    return dot / (math.sqrt(left_norm) * math.sqrt(right_norm))


def _build_provider(config: Any) -> EmbeddingProvider:
    """Pick a local provider. Never contacts a network."""
    backend = str(getattr(config, "embedding_backend", "auto") or "auto")
    dimensions = int(getattr(config, "embedding_dimensions", 384))
    model_path = str(getattr(config, "embedding_model_path", "") or "")
    model_name = str(getattr(config, "embedding_model", "") or "") or None

    if backend == "hash":
        return HashingEmbeddingProvider(dimensions=dimensions)
    if backend == "onnx":
        if not OnnxEmbeddingProvider.available(model_path or None):
            raise MemoryProviderError(
                "ONNX backend requested but onnxruntime, tokenizers or the "
                f"model at {model_path or DEFAULT_ONNX_MODEL} is missing")
        return OnnxEmbeddingProvider(model_path or None, dimensions=dimensions)
    if backend == "sentence-transformers":
        return LocalEmbeddingProvider(model_name, dimensions=dimensions)

    # auto: prefer a real local model, fall back to the deterministic hash
    # embedder so enabling embeddings never fails for lack of a download.
    if OnnxEmbeddingProvider.available(model_path or None):
        return OnnxEmbeddingProvider(model_path or None, dimensions=dimensions)
    if importlib.util.find_spec("sentence_transformers") is not None:
        return LocalEmbeddingProvider(model_name, dimensions=dimensions)
    log.info("no local embedding model installed; using deterministic hash "
             "embeddings (model_id=%s)", HashingEmbeddingProvider.MODEL_ID)
    return HashingEmbeddingProvider(dimensions=dimensions)


def build_adapter(
    config: Any, *, metrics: Optional[Any] = None
) -> EmbeddingAdapter:
    """Construct an adapter from validated configuration.

    Returns a disabled adapter when embedding is off or the provider cannot be
    constructed. Never raises: memory must work without this.
    """
    if not getattr(config, "embedding_enabled", False):
        return EmbeddingAdapter(
            provider=None, enabled=False,
            health=ProviderHealth(
                available=False, disabled_reason="disabled by configuration"),
        )
    try:
        provider = _build_provider(config)
    except Exception as exc:  # pragma: no cover - defensive
        log.warning("embedding provider could not be constructed",
                    extra={"error": str(exc)[:200]})
        return EmbeddingAdapter(
            provider=None, enabled=False,
            health=ProviderHealth(
                available=False,
                disabled_reason=f"provider unavailable: {exc}"[:200]),
        )
    adapter = EmbeddingAdapter(provider=provider, enabled=True)
    if metrics is not None:
        _ = metrics
    return adapter


__all__ = [
    "DEFAULT_ONNX_MODEL",
    "MIN_VECTOR_NORM",
    "EmbeddingAdapter",
    "EmbeddingProvider",
    "EmbeddingResult",
    "HashingEmbeddingProvider",
    "LocalEmbeddingProvider",
    "OnnxEmbeddingProvider",
    "ProviderHealth",
    "build_adapter",
    "cosine",
]