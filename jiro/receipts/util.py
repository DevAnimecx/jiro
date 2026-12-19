"""Shared helpers for the 0.6.3 receipts stack."""

from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List

RECEIPTS_SCHEMA = "jiro.receipts/v1"
PACKET_DISCLAIMER = (
    "Receipts support record-keeping and review. They are not a legal "
    "certification or a guarantee of source accuracy."
)
REFUSAL_PREFIX = "Insufficient evidence"

_REDACT_KEYS = (
    "api_key", "apikey", "key", "secret", "token", "password", "passwd",
    "authorization", "jwt_secret", "admin_key", "private_key",
)


def canonical_json(value: Any) -> str:
    """Deterministic compact JSON used for hashing."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, default=str)


def sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def hash_payload(value: Any) -> str:
    return sha256_text(canonical_json(value))


def iso_utc(ts: float) -> str:
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def now() -> float:
    return time.time()


def redact_secrets(value: Any) -> Any:
    """Recursively replace secret-looking configuration values."""
    if isinstance(value, dict):
        out: Dict[str, Any] = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(marker in lowered for marker in _REDACT_KEYS):
                out[key] = "<redacted>" if item not in (None, "") else item
            else:
                out[key] = redact_secrets(item)
        return out
    if isinstance(value, list):
        return [redact_secrets(item) for item in value]
    return value


def slug_tokens(text: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def unique_preserving(items: Iterable[str]) -> List[str]:
    seen = set()
    out: List[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out
