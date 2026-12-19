"""Jiro Search API — local-first, AI-native web search & scraping.

A drop-in, self-hosted alternative to SerpAPI: scrape Google, Bing and
DuckDuckGo directly, cache results locally, and expose them to AI agents
via REST, function-calling schemas and MCP.
"""

import os as _os

__version__ = "0.6.3"  # Self-hosted only: no cloud, no tiers, no license server
# The source constant is authoritative. Reading importlib.metadata here made
# editable / uv-tool installs report whatever stale dist-info happened to be
# left in site-packages (e.g. 0.4.0) instead of the code actually running.
__app_name__ = "jiro"
__tagline__ = "Local-first, AI-native search & scraping API"

# Integrity check on import (non-blocking in debug mode). The verifier needs a
# manifest shipped alongside the package; without one it can only log a noisy
# warning after paying the import cost, so skip loading it entirely.
_INTEGRITY_OK = True
if _os.path.exists(
    _os.path.join(_os.path.dirname(__file__), "integrity_manifest.json")
):
    try:
        from jiro.integrity import verify_package_integrity
        _INTEGRITY_OK = verify_package_integrity()
        if not _INTEGRITY_OK:
            import logging
            logging.getLogger("jiro").warning("package integrity check failed on import")
    except Exception:
        pass

# Lazy imports for heavy modules (avoid import overhead)
def __getattr__(name: str):
    if name == "search":
        from jiro import search as _search
        return _search
    if name == "HybridSearcher":
        from jiro.search.hybrid import HybridSearcher
        return HybridSearcher
    if name == "CrossEncoderReranker":
        from jiro.search.reranker import CrossEncoderReranker
        return CrossEncoderReranker
    if name == "EmbeddingModel":
        from jiro.search.embeddings import EmbeddingModel
        return EmbeddingModel
    if name == "RelevanceScorer":
        from jiro.search.relevance import RelevanceScorer
        return RelevanceScorer
    if name == "SearchFilter":
        from jiro.search.filters import SearchFilter
        return SearchFilter
    if name == "HighlightExtractor":
        from jiro.search.highlights import HighlightExtractor
        return HighlightExtractor
    if name == "AnswerSynthesizer":
        from jiro.search.answer import AnswerSynthesizer
        return AnswerSynthesizer
    if name == "MultiQuerySearcher":
        from jiro.search.multiquery import MultiQuerySearcher
        return MultiQuerySearcher
    if name == "integrations":
        from jiro import integrations as _integrations
        return _integrations
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "__version__",
    "__app_name__",
    "__tagline__",
    # Search modules (lazy-loaded)
    "search",
    "HybridSearcher",
    "CrossEncoderReranker",
    "EmbeddingModel",
    "RelevanceScorer",
    "SearchFilter",
    "HighlightExtractor",
    "AnswerSynthesizer",
    "MultiQuerySearcher",
    # Integrations
    "integrations",
]
