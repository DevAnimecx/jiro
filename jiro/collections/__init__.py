"""Private collections with SQLite FTS5 / BM25 retrieval (0.6.3)."""

from .service import (
    CollectionAccessError,
    CollectionError,
    CollectionNotFound,
    CollectionValidationError,
    CollectionsService,
    chunk_text,
    html_to_text,
    json_to_text,
)

__all__ = [
    "CollectionAccessError",
    "CollectionError",
    "CollectionNotFound",
    "CollectionValidationError",
    "CollectionsService",
    "chunk_text",
    "html_to_text",
    "json_to_text",
]
