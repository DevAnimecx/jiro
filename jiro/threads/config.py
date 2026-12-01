"""Validated configuration for research threads.

Follows the Phase 2/3 pattern: a frozen dataclass built from a settings mapping,
with every value clamped at construction. An invalid thread config disables the
feature rather than preventing the API from starting, because a thread is an
enhancement to search, not a dependency of it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from jiro.threads.errors import ThreadValidationError

DEFAULT_THREAD_CONFIG: dict[str, Any] = {
    "enabled": True,
    "auto_start": True,
    "resume_on_start": True,
    "assume_exclusive_on_start": True,
    "max_concurrent_queries": 4,
    "max_concurrent_fetches": 4,
    "max_results_per_query": 8,
    "max_sources": 12,
    "max_nodes": 40,
    "lease_ttl_seconds": 120.0,
    "default_token_budget": 20_000,
    "max_token_budget": 200_000,
    "max_instruction_chars": 2_000,
    "max_pending_steering": 20,
    "max_answer_chars": 20_000,
    "stage_timeout_seconds": 90.0,
    "sweep_interval_seconds": 30.0,
}


def _as_int(raw: Any, default: int, low: int, high: int, name: str) -> int:
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ThreadValidationError(f"{name} must be an integer") from exc
    return max(low, min(value, high))


def _as_float(raw: Any, default: float, low: float, high: float,
              name: str) -> float:
    if raw is None:
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ThreadValidationError(f"{name} must be a number") from exc
    return max(low, min(value, high))


@dataclass(frozen=True)
class ThreadConfig:
    """Effective thread limits.

    ``max_nodes`` is the DAG ceiling. A steer can add subtasks, so the cap is
    enforced at insertion rather than only at planning time.
    """

    enabled: bool = True
    auto_start: bool = True
    resume_on_start: bool = True
    assume_exclusive_on_start: bool = True
    max_concurrent_queries: int = 4
    max_concurrent_fetches: int = 4
    max_results_per_query: int = 8
    max_sources: int = 12
    max_nodes: int = 40
    lease_ttl_seconds: float = 120.0
    default_token_budget: int = 20_000
    max_token_budget: int = 200_000
    max_instruction_chars: int = 2_000
    max_pending_steering: int = 20
    max_answer_chars: int = 20_000
    stage_timeout_seconds: float = 90.0
    sweep_interval_seconds: float = 30.0

    @classmethod
    def from_settings(cls, settings: Any) -> "ThreadConfig":
        if settings is None:
            raw: Mapping[str, Any] = {}
        elif hasattr(settings, "raw") and isinstance(settings.raw, dict):
            raw = settings.raw.get("threads") or {}
        elif isinstance(settings, Mapping):
            raw = settings.get("threads") or {}
        else:
            raw = {}
        if not isinstance(raw, Mapping):
            raise ThreadValidationError(
                "threads config must be a mapping",
                details={"got": type(raw).__name__})
        merged = {**DEFAULT_THREAD_CONFIG, **dict(raw)}
        max_budget = _as_int(merged["max_token_budget"], 200_000, 1_000,
                             1_000_000, "max_token_budget")
        return cls(
            enabled=bool(merged["enabled"]),
            auto_start=bool(merged["auto_start"]),
            resume_on_start=bool(merged["resume_on_start"]),
            assume_exclusive_on_start=bool(
                merged["assume_exclusive_on_start"]),
            max_concurrent_queries=_as_int(
                merged["max_concurrent_queries"], 4, 1, 16,
                "max_concurrent_queries"),
            max_concurrent_fetches=_as_int(
                merged["max_concurrent_fetches"], 4, 1, 16,
                "max_concurrent_fetches"),
            max_results_per_query=_as_int(
                merged["max_results_per_query"], 8, 1, 20,
                "max_results_per_query"),
            max_sources=_as_int(merged["max_sources"], 12, 1, 40,
                                "max_sources"),
            max_nodes=_as_int(merged["max_nodes"], 40, 1, 200, "max_nodes"),
            lease_ttl_seconds=_as_float(
                merged["lease_ttl_seconds"], 120.0, 30.0, 3_600.0,
                "lease_ttl_seconds"),
            default_token_budget=_as_int(
                merged["default_token_budget"], 20_000, 1_000, max_budget,
                "default_token_budget"),
            max_token_budget=max_budget,
            max_instruction_chars=_as_int(
                merged["max_instruction_chars"], 2_000, 1, 8_000,
                "max_instruction_chars"),
            max_pending_steering=_as_int(
                merged["max_pending_steering"], 20, 1, 100,
                "max_pending_steering"),
            max_answer_chars=_as_int(
                merged["max_answer_chars"], 20_000, 1_000, 120_000,
                "max_answer_chars"),
            stage_timeout_seconds=_as_float(
                merged["stage_timeout_seconds"], 90.0, 10.0, 600.0,
                "stage_timeout_seconds"),
            sweep_interval_seconds=_as_float(
                merged["sweep_interval_seconds"], 30.0, 0.0, 3_600.0,
                "sweep_interval_seconds"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "auto_start": self.auto_start,
            "resume_on_start": self.resume_on_start,
            "assume_exclusive_on_start": self.assume_exclusive_on_start,
            "max_concurrent_queries": self.max_concurrent_queries,
            "max_concurrent_fetches": self.max_concurrent_fetches,
            "max_results_per_query": self.max_results_per_query,
            "max_sources": self.max_sources,
            "max_nodes": self.max_nodes,
            "lease_ttl_seconds": self.lease_ttl_seconds,
            "default_token_budget": self.default_token_budget,
            "max_token_budget": self.max_token_budget,
            "max_instruction_chars": self.max_instruction_chars,
            "max_pending_steering": self.max_pending_steering,
            "max_answer_chars": self.max_answer_chars,
            "stage_timeout_seconds": self.stage_timeout_seconds,
            "sweep_interval_seconds": self.sweep_interval_seconds,
        }


def thread_config(**overrides: Any) -> ThreadConfig:
    """Build a config from defaults plus test-friendly overrides."""
    return ThreadConfig.from_settings({"threads": {**DEFAULT_THREAD_CONFIG,
                                                   **overrides}})


__all__ = ["DEFAULT_THREAD_CONFIG", "ThreadConfig", "thread_config"]
