"""Alert dispatch: webhook, local log and the MCP events stream.

The event row is always written by the manager before dispatch, so ``mcp`` is
the zero-configuration alert: any client polling ``events/poll`` sees it. A
webhook is best effort and never fails the check that produced it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional

from jiro.log import get_logger
from jiro.watch.errors import WatchValidationError
from jiro.watch.types import WatchCheck, WatchEvent, WatchRule

log = get_logger("jiro.watch.alerts")

PostJson = Callable[[str, Dict[str, Any], float], Awaitable[Dict[str, Any]]]


@dataclass(frozen=True)
class AlertSpec:
    kind: str
    target: str = ""

    def normalized(self) -> str:
        return f"{self.kind}:{self.target}" if self.target else self.kind


def parse_alert(raw: Optional[str]) -> AlertSpec:
    value = (raw or "mcp").strip()
    lowered = value.lower()
    if lowered in ("", "mcp", "event", "events"):
        return AlertSpec("mcp")
    if lowered in ("none", "off", "false", "0"):
        return AlertSpec("none")
    if lowered in ("log", "cli", "console"):
        return AlertSpec("log")
    if lowered.startswith("webhook:"):
        target = value[len("webhook:"):].strip()
    elif lowered.startswith("webhook="):
        target = value[len("webhook="):].strip()
    else:
        target = ""
    if target:
        if not target.lower().startswith(("http://", "https://")):
            raise WatchValidationError(
                "webhook alert needs an http(s) URL",
                details={"alert": value[:120]})
        return AlertSpec("webhook", target)
    if lowered.startswith(("http://", "https://")):
        return AlertSpec("webhook", value)
    raise WatchValidationError(
        "unknown alert; use mcp, log, none or webhook:https://...",
        details={"alert": value[:120]})


async def _post_json(url: str, payload: Dict[str, Any], timeout: float) -> Dict[str, Any]:
    import httpx

    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(url, json=payload)
        return {
            "ok": response.is_success,
            "status": response.status_code,
        }


class AlertDispatcher:
    """Dispatch a change notification without ever raising into the checker."""

    def __init__(
        self, *, post_json: Optional[PostJson] = None,
        timeout: float = 10.0,
    ) -> None:
        self._post_json = post_json or _post_json
        self._timeout = timeout

    async def dispatch(
        self, rule: WatchRule, check: WatchCheck, event: WatchEvent,
    ) -> Dict[str, Any]:
        try:
            spec = parse_alert(rule.alert)
        except WatchValidationError as exc:
            log.warning("watch alert is invalid", extra={
                "rule_id": rule.id, "error": exc.message})
            return {"kind": "invalid", "ok": False, "error": exc.message}

        if spec.kind == "none":
            return {"kind": "none", "ok": True, "skipped": True}
        if spec.kind in ("mcp", "log"):
            log.info("watch change detected", extra={
                "rule_id": rule.id, "check_id": check.id,
                "kind": rule.kind.value, "target": rule.target[:120],
                "summary": check.summary[:200]})
            return {"kind": spec.kind, "ok": True}

        payload = {
            "type": event.type,
            "rule": rule.to_dict(),
            "check": check.to_dict(),
            "event": event.payload,
        }
        try:
            outcome = await self._post_json(
                spec.target, payload, self._timeout)
            return {"kind": "webhook", "target": spec.target, **outcome}
        except Exception as exc:  # network failure is not a check failure
            log.warning("watch webhook failed", extra={
                "rule_id": rule.id, "error": str(exc)[:200]})
            return {"kind": "webhook", "target": spec.target, "ok": False,
                    "error": str(exc)[:200]}


__all__ = ["AlertDispatcher", "AlertSpec", "parse_alert"]
