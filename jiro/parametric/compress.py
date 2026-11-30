"""Token estimation and budgeted claim selection.

The tokenizer is loaded lazily and never on import. ``tiktoken`` fetches its
BPE file over the network on first use; doing that at import time made every
CLI command that builds the app block for minutes on a slow or filtered
connection. Budgeting does not need exact token counts, so a stalled load
falls back to a chars/4 estimator for the current process.
"""

from __future__ import annotations

import os
import threading
from typing import Any, Dict, List, Tuple

_ENC = None
_STATE = "unloaded"  # "unloaded" | "ready" | "fallback"
_LOCK = threading.Lock()

#: How long to wait for tiktoken before budgeting with the estimator.
#: Override with JIRO_TOKENIZER_TIMEOUT (seconds).
_LOAD_TIMEOUT = float(os.environ.get("JIRO_TOKENIZER_TIMEOUT", "2"))


def _load() -> None:
    global _ENC, _STATE
    try:
        import tiktoken

        _ENC = tiktoken.get_encoding("o200k_base")
        _STATE = "ready"
    except Exception:  # pragma: no cover - depends on optional install/network
        _ENC = None
        _STATE = "fallback"


def _encoder():
    global _ENC, _STATE
    if _STATE != "unloaded":
        # A background load may have completed since the fallback was set.
        return _ENC
    with _LOCK:
        if _STATE != "unloaded":
            return _ENC
        loader = threading.Thread(target=_load, name="jiro-tokenizer", daemon=True)
        loader.start()
        loader.join(timeout=_LOAD_TIMEOUT)
        if _STATE == "unloaded":
            # Slow or blocked download: do not hold the request path open.
            _ENC = None
            _STATE = "fallback"
    return _ENC


def tokenizer_name() -> str:
    """Name of the tokenizer that will be used for this process."""
    _encoder()
    return "tiktoken:o200k_base" if _ENC is not None else "estimator:chars/4"


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    enc = _encoder()
    if enc is not None:
        return len(enc.encode(text))
    return max(1, (len(text) + 3) // 4)


def claim_cost(claim: Dict[str, Any]) -> int:
    # 12 tokens approximates JSON keys, source ids, and punctuation overhead.
    return estimate_tokens(str(claim.get("text") or "")) + 12


def select_claims(
    claims: List[Dict[str, Any]],
    *,
    max_tokens: int,
    reserved_tokens: int = 0,
) -> Tuple[List[Dict[str, Any]], int, int]:
    """Greedy knapsack. Returns selected, used tokens, omitted count."""
    available = max(0, max_tokens - reserved_tokens)
    selected: List[Dict[str, Any]] = []
    used = 0
    omitted = 0

    ordered = sorted(
        claims,
        key=lambda c: (
            -float(c.get("score") or 0),
            -len(c.get("source_ids") or []),
            -len(str(c.get("text") or "")),
        ),
    )
    for claim in ordered:
        cost = claim_cost(claim)
        if cost > available - used:
            omitted += 1
            continue
        selected.append(claim)
        used += cost
    return selected, used, omitted
