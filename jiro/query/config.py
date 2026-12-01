"""Validated configuration for the web query surface."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from jiro.query.errors import WebQueryError

DEFAULT_WEB_QUERY_CONFIG: dict[str, Any] = {
    "enabled": True,
    "default_limit": 10,
    "max_limit": 50,
    "fetch_top": 3,
    "max_tokens": 1200,
    "parallel_engines": 3,
    "record_trust": True,
}


def _as_bool(raw: Any, default: bool) -> bool:
    if raw is None:
        return default
    if isinstance(raw, str):
        return raw.strip().lower() in ("1", "true", "yes", "on")
    return bool(raw)


def _as_int(raw: Any, default: int, low: int, high: int, name: str) -> int:
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise WebQueryError(f"{name} must be an integer") from exc
    return max(low, min(value, high))


@dataclass(frozen=True)
class WebQueryConfig:
    enabled: bool = True
    default_limit: int = 10
    max_limit: int = 50
    fetch_top: int = 3
    max_tokens: int = 1200
    parallel_engines: int = 3
    record_trust: bool = True

    @classmethod
    def from_settings(cls, settings: Any) -> "WebQueryConfig":
        if settings is None:
            raw: Mapping[str, Any] = {}
        elif hasattr(settings, "raw") and isinstance(settings.raw, dict):
            raw = settings.raw.get("web_query") or {}
        elif isinstance(settings, Mapping):
            raw = settings.get("web_query") or {}
        else:
            raw = {}
        if not isinstance(raw, Mapping):
            raise WebQueryError("web_query config must be a mapping")
        merged = {**DEFAULT_WEB_QUERY_CONFIG, **dict(raw)}
        max_limit = _as_int(merged["max_limit"], 50, 1, 100, "max_limit")
        return cls(
            enabled=_as_bool(merged["enabled"], True),
            default_limit=_as_int(
                merged["default_limit"], 10, 1, max_limit, "default_limit"),
            max_limit=max_limit,
            fetch_top=_as_int(merged["fetch_top"], 3, 0, 10, "fetch_top"),
            max_tokens=_as_int(
                merged["max_tokens"], 1200, 200, 8000, "max_tokens"),
            parallel_engines=_as_int(
                merged["parallel_engines"], 3, 1, 5, "parallel_engines"),
            record_trust=_as_bool(merged["record_trust"], True),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "default_limit": self.default_limit,
            "max_limit": self.max_limit,
            "fetch_top": self.fetch_top,
            "max_tokens": self.max_tokens,
            "parallel_engines": self.parallel_engines,
            "record_trust": self.record_trust,
        }


def web_query_config(**overrides: Any) -> WebQueryConfig:
    return WebQueryConfig.from_settings(
        {"web_query": {**DEFAULT_WEB_QUERY_CONFIG, **overrides}})


__all__ = [
    "DEFAULT_WEB_QUERY_CONFIG",
    "WebQueryConfig",
    "web_query_config",
]
