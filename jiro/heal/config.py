"""Validated configuration for self-healing scrapers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from jiro.heal.errors import HealConfigError

DEFAULT_HEAL_CONFIG: dict[str, Any] = {
    "enabled": True,
    # A repair is accepted only when this share of the sample pages passes.
    "min_pass_rate": 0.8,
    "min_samples": 3,
    "max_samples": 20,
    "max_dom_chars": 20_000,
    # Use a configured BYOK/local model first; the deterministic repair is
    # always available when the model is missing or returns bad JSON.
    "use_llm": True,
}


def _as_bool(raw: Any, default: bool) -> bool:
    if raw is None:
        return default
    if isinstance(raw, str):
        return raw.strip().lower() in ("1", "true", "yes", "on")
    return bool(raw)


def _as_float(raw: Any, default: float, low: float, high: float,
              name: str) -> float:
    if raw is None:
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise HealConfigError(f"{name} must be a number") from exc
    return max(low, min(value, high))


def _as_int(raw: Any, default: int, low: int, high: int, name: str) -> int:
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise HealConfigError(f"{name} must be an integer") from exc
    return max(low, min(value, high))


@dataclass(frozen=True)
class HealConfig:
    enabled: bool = True
    min_pass_rate: float = 0.8
    min_samples: int = 3
    max_samples: int = 20
    max_dom_chars: int = 20_000
    use_llm: bool = True

    @classmethod
    def from_settings(cls, settings: Any) -> "HealConfig":
        if settings is None:
            raw: Mapping[str, Any] = {}
        elif hasattr(settings, "raw") and isinstance(settings.raw, dict):
            raw = settings.raw.get("heal") or {}
        elif isinstance(settings, Mapping):
            raw = settings.get("heal") or {}
        else:
            raw = {}
        if not isinstance(raw, Mapping):
            raise HealConfigError("heal config must be a mapping")
        merged = {**DEFAULT_HEAL_CONFIG, **dict(raw)}
        min_samples = _as_int(
            merged["min_samples"], 3, 1, 10, "min_samples")
        max_samples = _as_int(
            merged["max_samples"], 20, min_samples, 100, "max_samples")
        return cls(
            enabled=_as_bool(merged["enabled"], True),
            min_pass_rate=_as_float(
                merged["min_pass_rate"], 0.8, 0.5, 1.0, "min_pass_rate"),
            min_samples=min_samples,
            max_samples=max_samples,
            max_dom_chars=_as_int(
                merged["max_dom_chars"], 20_000, 2_000, 200_000,
                "max_dom_chars"),
            use_llm=_as_bool(merged["use_llm"], True),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "min_pass_rate": self.min_pass_rate,
            "min_samples": self.min_samples,
            "max_samples": self.max_samples,
            "max_dom_chars": self.max_dom_chars,
            "use_llm": self.use_llm,
        }


def heal_config(**overrides: Any) -> HealConfig:
    return HealConfig.from_settings(
        {"heal": {**DEFAULT_HEAL_CONFIG, **overrides}})


__all__ = ["DEFAULT_HEAL_CONFIG", "HealConfig", "heal_config"]
