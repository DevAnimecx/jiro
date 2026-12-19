"""Runtime LLM configuration for the SuperJiro UI (bridge-token guarded).

Jiro keeps a single operator-owned LLM configuration. The SuperJiro frontend
stores BYOK keys on its own server and pushes the active provider/model/key
here over loopback with a shared bridge token. The token lives in
``JIRO_SUPERJIRO_TOKEN`` or ``~/.jiro/superjiro/bridge-token``.
"""

from __future__ import annotations

import hmac
import os
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator

from jiro.ai.llm import LLM, PROVIDERS, normalize_provider_name
from jiro.errors import JiroError

router = APIRouter(prefix="/admin", tags=["admin"])

_TOKEN_HEADER = "X-SuperJiro-Token"


def _bridge_error(message: str) -> JiroError:
    return JiroError(message, status_code=403, code="superjiro_bridge_denied")


def _read_token() -> str:
    env = os.environ.get("JIRO_SUPERJIRO_TOKEN", "").strip()
    if env:
        return env
    path = Path(
        os.environ.get(
            "SUPERJIRO_TOKEN_FILE",
            str(Path("~/.jiro/superjiro/bridge-token").expanduser()),
        )
    )
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def require_bridge(request: Request) -> None:
    expected = _read_token()
    presented = request.headers.get(_TOKEN_HEADER, "")
    if not expected or not presented or not hmac.compare_digest(expected, presented):
        raise _bridge_error("bridge token required")


class RuntimeLLMConfig(BaseModel):
    provider: str = Field(min_length=1, max_length=40)
    model: Optional[str] = Field(default=None, max_length=200)
    api_key: Optional[str] = Field(default=None, max_length=4000)
    base_url: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("provider")
    @classmethod
    def _provider(cls, value: str) -> str:
        return normalize_provider_name(value)

    @field_validator("base_url")
    @classmethod
    def _base_url(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        value = value.strip().rstrip("/")
        if not value:
            return ""
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("base_url must be an http(s) URL")
        return value


def _mask_key(key: str) -> str:
    key = (key or "").strip()
    if not key:
        return ""
    if len(key) <= 4:
        return "•" * len(key)
    return f"…{key[-4:]}"


def _current(request: Request) -> Dict[str, Any]:
    runtime = getattr(request.app.state, "runtime_llm", None)
    if runtime:
        return dict(runtime)
    settings_llm = request.app.state.settings.llm
    return {
        "provider": normalize_provider_name(settings_llm.get("provider")),
        "model": settings_llm.get("model") or "gpt-4o-mini",
        "api_key": settings_llm.get("api_key") or "",
        "base_url": settings_llm.get("base_url") or "",
    }


def _public(config: Dict[str, Any], request: Request) -> Dict[str, Any]:
    key = config.get("api_key") or ""
    llm = getattr(request.app.state, "llm", None)
    return {
        "provider": config.get("provider"),
        "model": config.get("model"),
        "base_url": config.get("base_url") or "",
        "has_key": bool(key) or config.get("provider") == "ollama",
        "key_masked": _mask_key(key),
        "available": bool(llm.available) if llm is not None else bool(key),
        "providers": sorted(PROVIDERS.keys()),
    }


@router.get("/llm", summary="Read active runtime LLM config (masked)")
async def get_llm_config(
    request: Request,
    _: None = Depends(require_bridge),
) -> Dict[str, Any]:
    return _public(_current(request), request)


@router.put("/llm", summary="Apply runtime LLM config (SuperJiro bridge)")
async def put_llm_config(
    request: Request,
    body: RuntimeLLMConfig,
    _: None = Depends(require_bridge),
) -> Dict[str, Any]:
    provider = normalize_provider_name(body.provider)
    if provider not in PROVIDERS:
        raise _bridge_error(f"unsupported provider '{provider}'")
    current = _current(request)
    api_key = body.api_key
    if api_key is None and provider == current.get("provider"):
        api_key = current.get("api_key") or ""
    base_url = body.base_url if body.base_url is not None else ""
    if provider == "custom" and not base_url:
        raise _bridge_error("custom provider requires a base_url")

    settings = request.app.state.settings
    new_llm = LLM(
        settings,
        provider=provider,
        model=(body.model or None),
        api_key=(api_key or ""),
        base_url=(base_url or None),
    )
    # Validate that the provider builds before swapping it in.
    new_llm._build()

    request.app.state.llm = new_llm
    agent = getattr(request.app.state, "agent", None)
    if agent is not None:
        agent.llm = new_llm
    runtime = {
        "provider": provider,
        "model": new_llm.model,
        "api_key": api_key or "",
        "base_url": base_url,
    }
    request.app.state.runtime_llm = runtime
    return _public(runtime, request)


@router.post("/llm/test", summary="Test an LLM configuration (SuperJiro bridge)")
async def test_llm_config(
    request: Request,
    body: RuntimeLLMConfig,
    _: None = Depends(require_bridge),
) -> Dict[str, Any]:
    provider = normalize_provider_name(body.provider)
    if provider not in PROVIDERS:
        return {"ok": False, "error": f"unsupported provider '{provider}'"}
    current = _current(request)
    api_key = body.api_key
    if not api_key and provider == current.get("provider"):
        api_key = current.get("api_key") or ""
    base_url = (body.base_url or "").strip().rstrip("/")
    if provider == "custom" and not base_url:
        return {"ok": False, "error": "custom provider requires a base_url"}
    try:
        llm = LLM(
            request.app.state.settings,
            provider=provider,
            model=(body.model or None),
            api_key=(api_key or ""),
            base_url=(base_url or None),
        )
        reply = await llm.complete(
            [{"role": "user", "content": "Reply with exactly: OK"}],
            system="You are a connection test. Reply with exactly OK.",
        )
        return {"ok": True, "reply": (reply or "")[:120],
                "provider": provider, "model": llm.model}
    except Exception as exc:  # pragma: no cover - network paths
        return {"ok": False, "error": str(exc)[:300],
                "provider": provider, "model": body.model or ""}
