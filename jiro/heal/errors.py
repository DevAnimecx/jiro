"""Errors raised by the self-healing subsystem."""

from __future__ import annotations

from typing import Any, Dict, Optional


class HealError(Exception):
    def __init__(self, message: str, *,
                 details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        return {"error": self.message, "details": dict(self.details)}


class HealConfigError(HealError):
    """The ``heal:`` section is malformed."""


class HealNotFound(HealError):
    """No schema or sample exists for the requested scraper."""


class HealValidationError(HealError):
    """A schema or candidate is malformed."""


class HealDisabled(HealError):
    """Healing is disabled by configuration."""


__all__ = [
    "HealConfigError",
    "HealDisabled",
    "HealError",
    "HealNotFound",
    "HealValidationError",
]
