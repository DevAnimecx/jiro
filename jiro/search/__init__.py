"""Search intelligence module for Jiro v0.2.

Provides hybrid search, relevance scoring, filters, highlights, answer synthesis,
multi-query search capabilities, and structured output extraction.

Exports are resolved lazily: importing a lightweight submodule such as
``jiro.search.filters`` must not pull in numpy, embeddings and the hybrid
searcher (about 0.3s of startup on every uncached search).
"""

from __future__ import annotations

from jiro._lazy import lazy_exports

__all__ = [
    # Hybrid search
    "HybridSearcher",
    # Reranker
    "CrossEncoderReranker",
    "rerank",
    # Embeddings
    "EmbeddingModel",
    "embed_texts",
    "semantic_similarity",
    # Relevance
    "RelevanceScorer",
    "RelevanceScore",
    "RelevanceBreakdown",
    # Filters
    "SearchFilter",
    "FilterConfig",
    "get_engines_for_category",
    # Highlights
    "HighlightExtractor",
    "extract_highlights_from_content",
    # Answer
    "AnswerSynthesizer",
    "AnswerResult",
    # Multi-query
    "MultiQuerySearcher",
    "MultiQueryRequest",
    "generate_sub_queries",
    # Structured extraction
    "StructuredExtractor",
    "ExtractionResult",
    "SchemaValidator",
    "extract_structured",
]

lazy_exports(globals(), {
    "HybridSearcher": "jiro.search.hybrid",
    "CrossEncoderReranker": "jiro.search.reranker",
    "rerank": "jiro.search.reranker",
    "EmbeddingModel": "jiro.search.embeddings",
    "embed_texts": "jiro.search.embeddings",
    "semantic_similarity": "jiro.search.embeddings",
    "RelevanceScorer": "jiro.search.relevance",
    "RelevanceScore": "jiro.search.relevance",
    "RelevanceBreakdown": "jiro.search.relevance",
    "SearchFilter": "jiro.search.filters",
    "FilterConfig": "jiro.search.filters",
    "get_engines_for_category": "jiro.search.filters",
    "HighlightExtractor": "jiro.search.highlights",
    "extract_highlights_from_content": "jiro.search.highlights",
    "AnswerSynthesizer": "jiro.search.answer",
    "AnswerResult": "jiro.search.answer",
    "MultiQuerySearcher": "jiro.search.multiquery",
    "MultiQueryRequest": "jiro.search.multiquery",
    "generate_sub_queries": "jiro.search.multiquery",
    "StructuredExtractor": "jiro.search.structured",
    "ExtractionResult": "jiro.search.structured",
    "SchemaValidator": "jiro.search.structured",
    "extract_structured": "jiro.search.structured",
})
