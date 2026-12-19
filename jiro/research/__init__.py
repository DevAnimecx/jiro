"""Jiro v0.4.0 Phase 3: Autonomous Research Engine.

This package implements a self-contained research engine that:

1. **Plans** investigations from a question (deterministic + LLM-refined)
2. **Searches** multiple providers with budget accounting
3. **Extracts** evidence from sources with citation tracking
4. **Assesses** claims with confidence labels and contradiction detection
5. **Loops** with a bounded stopping policy (budget, evidence, iterations)
6. **Synthesises** a cited report persisted to durable storage

All components reuse Phase 1's durable runtime and Phase 2's cognitive memory.

Exports are resolved lazily so importing a submodule such as
``jiro.research.models`` (used by threads/CLI) does not pull in the search
engine stack via ``jiro.research.search``.
"""

from __future__ import annotations

from jiro._lazy import lazy_exports

_CONFIG = "jiro.research.config"
_ERRORS = "jiro.research.errors"
_MODELS = "jiro.research.models"
_PLANNER = "jiro.research.planner"
_REPOSITORY = "jiro.research.repository"
_SEARCH = "jiro.research.search"

lazy_exports(globals(), {
    # Config
    "ResearchConfig": _CONFIG,
    "research_config": _CONFIG,
    # Errors
    "CitationError": _ERRORS,
    "ResearchBudgetExceeded": _ERRORS,
    "ResearchCancelled": _ERRORS,
    "ResearchError": _ERRORS,
    "ResearchNoEvidence": _ERRORS,
    "ResearchProviderError": _ERRORS,
    "ResearchValidationError": _ERRORS,
    "SourceFetchError": _ERRORS,
    # Models
    "DEFAULT_MAX_DURATION_SECONDS": _MODELS,
    "DEFAULT_MAX_EXTRACTIONS": _MODELS,
    "DEFAULT_MAX_ITERATIONS": _MODELS,
    "DEFAULT_MAX_QUERIES": _MODELS,
    "DEFAULT_MAX_REPORT_CHARS": _MODELS,
    "DEFAULT_MAX_SOURCES": _MODELS,
    "PlannedQuery": _MODELS,
    "ResearchBudget": _MODELS,
    "ResearchPlan": _MODELS,
    "ResearchRequest": _MODELS,
    "SubQuestion": _MODELS,
    # Planner
    "MAX_SUBQUESTIONS": _PLANNER,
    # Repository
    "CHECKPOINT_VERSION": _REPOSITORY,
    "ClaimRecord": _REPOSITORY,
    "EvidenceRecord": _REPOSITORY,
    "ResearchRecord": _REPOSITORY,
    "ResearchRepository": _REPOSITORY,
    "SourceRecord": _REPOSITORY,
    # Search
    "ResearchSearchAdapter": _SEARCH,
    "SearchOutcome": _SEARCH,
})

__all__ = [
    # Config
    "ResearchConfig",
    "research_config",
    # Errors
    "CitationError",
    "ResearchBudgetExceeded",
    "ResearchCancelled",
    "ResearchError",
    "ResearchNoEvidence",
    "ResearchProviderError",
    "ResearchValidationError",
    "SourceFetchError",
    # Models
    "DEFAULT_MAX_DURATION_SECONDS",
    "DEFAULT_MAX_EXTRACTIONS",
    "DEFAULT_MAX_ITERATIONS",
    "DEFAULT_MAX_QUERIES",
    "DEFAULT_MAX_REPORT_CHARS",
    "DEFAULT_MAX_SOURCES",
    "MAX_SUBQUESTIONS",
    "PlannedQuery",
    "ResearchBudget",
    "ResearchPlan",
    "ResearchRequest",
    "SubQuestion",
    # Repository
    "CHECKPOINT_VERSION",
    "ClaimRecord",
    "EvidenceRecord",
    "ResearchRecord",
    "ResearchRepository",
    "SourceRecord",
    # Search
    "ResearchSearchAdapter",
    "SearchOutcome",
]
