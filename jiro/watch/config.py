"""Validated configuration for live web monitoring.

Same pattern as the runtime, memory and thread configs: every value is clamped
at construction and a bad watch config disables the feature rather than stopping
the API from serving search.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from jiro.watch.errors import WatchValidationError

DEFAULT_WATCH_CONFIG: dict[str, Any] = {
    "enabled": True,
    # How often the in-process scheduler looks for due rules. This bounds alert
    # latency after a check detects a change; it is not the polling interval.
    "tick_seconds": 10.0,
    "min_interval_seconds": 60.0,
    "max_interval_seconds": 2_592_000.0,   # 30 days
    "max_concurrent_checks": 2,
    "request_timeout_seconds": 30.0,
    "max_snapshot_chars": 200_000,
    "history_days": 30,
    "max_rules": 200,
    "semantic": False,                     # opt-in ONNX embeddings
    "webhook_timeout_seconds": 10.0,
}


def _as_int(raw: Any, default: int, low: int, high: int, name: str) -> int:
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise WatchValidationError(f"{name} must be an integer") from exc
    return max(low, min(value, high))


def _as_float(raw: Any, default: float, low: float, high: float,
              name: str) -> float:
    if raw is None:
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise WatchValidationError(f"{name} must be a number") from exc
    return max(low, min(value, high))


def _as_bool(raw: Any, default: bool) -> bool:
    if raw is None:
        return default
    if isinstance(raw, str):
        return raw.strip().lower() in ("1", "true", "yes", "on")
    return bool(raw)


@dataclass(frozen=True)
class WatchConfig:
    enabled: bool = True
    tick_seconds: float = 10.0
    min_interval_seconds: float = 60.0
    max_interval_seconds: float = 2_592_000.0
    max_concurrent_checks: int = 2
    request_timeout_seconds: float = 30.0
    max_snapshot_chars: int = 200_000
    history_days: int = 30
    max_rules: int = 200
    semantic: bool = False
    webhook_timeout_seconds: float = 10.0

    @classmethod
    def from_settings(cls, settings: Any) -> "WatchConfig":
        if settings is None:
            raw: Mapping[str, Any] = {}
        elif hasattr(settings, "raw") and isinstance(settings.raw, dict):
            raw = settings.raw.get("watch") or {}
        elif isinstance(settings, Mapping):
            raw = settings.get("watch") or {}
        else:
            raw = {}
        if not isinstance(raw, Mapping):
            raise WatchValidationError(
                "watch config must be a mapping",
                details={"got": type(raw).__name__})
        merged = {**DEFAULT_WATCH_CONFIG, **dict(raw)}
        min_interval = _as_float(
            merged["min_interval_seconds"], 60.0, 1.0, 86_400.0,
            "min_interval_seconds")
        max_interval = _as_float(
            merged["max_interval_seconds"], 2_592_000.0, min_interval,
            31_536_000.0, "max_interval_seconds")
        return cls(
            enabled=_as_bool(merged["enabled"], True),
            tick_seconds=_as_float(
                merged["tick_seconds"], 10.0, 1.0, 300.0, "tick_seconds"),
            min_interval_seconds=min_interval,
            max_interval_seconds=max_interval,
            max_concurrent_checks=_as_int(
                merged["max_concurrent_checks"], 2, 1, 8,
                "max_concurrent_checks"),
            request_timeout_seconds=_as_float(
                merged["request_timeout_seconds"], 30.0, 5.0, 300.0,
                "request_timeout_seconds"),
            max_snapshot_chars=_as_int(
                merged["max_snapshot_chars"], 200_000, 10_000, 2_000_000,
                "max_snapshot_chars"),
            history_days=_as_int(
                merged["history_days"], 30, 1, 365, "history_days"),
            max_rules=_as_int(merged["max_rules"], 200, 1, 1_000, "max_rules"),
            semantic=_as_bool(merged["semantic"], False),
            webhook_timeout_seconds=_as_float(
                merged["webhook_timeout_seconds"], 10.0, 1.0, 60.0,
                "webhook_timeout_seconds"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "tick_seconds": self.tick_seconds,
            "min_interval_seconds": self.min_interval_seconds,
            "max_interval_seconds": self.max_interval_seconds,
            "max_concurrent_checks": self.max_concurrent_checks,
            "request_timeout_seconds": self.request_timeout_seconds,
            "max_snapshot_chars": self.max_snapshot_chars,
            "history_days": self.history_days,
            "max_rules": self.max_rules,
            "semantic": self.semantic,
            "webhook_timeout_seconds": self.webhook_timeout_seconds,
        }


def watch_config(**overrides: Any) -> WatchConfig:
    """Build a config from defaults plus test-friendly overrides."""
    return WatchConfig.from_settings({"watch": {**DEFAULT_WATCH_CONFIG,
                                                **overrides}})


__all__ = ["DEFAULT_WATCH_CONFIG", "WatchConfig", "watch_config"]
