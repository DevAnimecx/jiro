"""The watch manager: create rules, check them, diff and alert.

The manager is transport-free. The CLI, the server scheduler and the MCP events
extension are thin adapters over this class. It never reaches the network by
itself: search and fetch are injected, which is what makes the tests offline.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional

from jiro.db import Database
from jiro.log import get_logger
from jiro.watch.alerts import AlertDispatcher, parse_alert
from jiro.watch.config import WatchConfig
from jiro.watch.diff import (
    canonical_hash,
    diff_text,
    first_difference,
    load_onnx_embedder,
    normalize_text,
    semantic_similarity,
    truncate,
)
from jiro.watch.errors import (
    WatchConflict,
    WatchNotFound,
    WatchValidationError,
)
from jiro.watch.rules import WatchRepository
from jiro.watch.types import (
    CheckStatus,
    WatchCheck,
    WatchEvent,
    WatchEventType,
    WatchKind,
    WatchRule,
    new_check_id,
    new_rule_id,
)

log = get_logger("jiro.watch.manager")

SearchFn = Callable[[str, Optional[str]], Awaitable[List[Dict[str, Any]]]]
FetchFn = Callable[[str], Awaitable[Dict[str, Any]]]

_DURATION = re.compile(r"^(\d+(?:\.\d+)?)\s*([smhdw])$")
_UNITS = {"s": 1, "m": 60, "h": 3_600, "d": 86_400, "w": 604_800}
_PLATFORM_DOMAINS = {
    "reddit": "reddit.com",
    "twitter": "x.com",
    "x": "x.com",
    "youtube": "youtube.com",
    "linkedin": "linkedin.com",
    "tiktok": "tiktok.com",
    "instagram": "instagram.com",
    "facebook": "facebook.com",
    "threads": "threads.net",
    "hackernews": "news.ycombinator.com",
    "bluesky": "bsky.app",
    "telegram": "t.me",
    "pinterest": "pinterest.com",
}


def parse_duration(value: Any, *, field: str = "interval") -> float:
    """Parse ``30s``, ``5m``, ``1h``, ``7d`` or a number of seconds."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = float(value)
    else:
        text = str(value or "").strip().lower()
        if text.isdigit():
            seconds = float(text)
        else:
            match = _DURATION.match(text)
            if match is None:
                raise WatchValidationError(
                    f"{field} must look like 30s, 5m, 1h or 7d",
                    details={"value": text[:40]})
            seconds = float(match.group(1)) * _UNITS[match.group(2)]
    if seconds <= 0:
        raise WatchValidationError(f"{field} must be positive")
    return seconds


def condition_matches(condition: str, text: str) -> bool:
    """Apply the rule's alert condition to the newly observed text."""
    normalized = (condition or "changed").strip()
    lowered = normalized.lower()
    if lowered == "changed":
        return True
    haystack = normalize_text(text).lower()
    if lowered.startswith("contains:"):
        needle = normalized.split(":", 1)[1].strip()
        return bool(needle) and needle.lower() in haystack
    if lowered.startswith("not_contains:"):
        needle = normalized.split(":", 1)[1].strip()
        return bool(needle) and needle.lower() not in haystack
    return True


def _validate_condition(condition: str) -> str:
    value = (condition or "changed").strip()
    lowered = value.lower()
    if lowered in ("changed", "any"):
        return "changed"
    for prefix in ("contains:", "not_contains:"):
        if lowered.startswith(prefix):
            needle = value.split(":", 1)[1].strip()
            if not needle:
                raise WatchValidationError(
                    f"{prefix} needs a value",
                    details={"condition": value[:120]})
            return f"{prefix}{needle}"
    raise WatchValidationError(
        "condition must be 'changed', 'contains:TEXT' or 'not_contains:TEXT'",
        details={"condition": value[:120]})


def _safe_error(exc: BaseException) -> str:
    name = type(exc).__name__
    message = str(exc).strip().replace("\n", " ")[:300]
    return f"{name}: {message}" if message else name


class WatchManager:
    """Create, schedule, check and alert on watch rules."""

    def __init__(
        self,
        db: Database,
        *,
        repo: Optional[WatchRepository] = None,
        config: Optional[WatchConfig] = None,
        search: Optional[SearchFn] = None,
        fetch: Optional[FetchFn] = None,
        alerts: Optional[AlertDispatcher] = None,
        clock: Callable[[], float] = time.time,
        embedder: Any = None,
    ) -> None:
        self._db = db
        self._config = config or WatchConfig()
        self._repo = repo or WatchRepository(db, clock=clock)
        self._search = search
        self._fetch = fetch
        self._alerts = alerts or AlertDispatcher(
            timeout=self._config.webhook_timeout_seconds)
        self._clock = clock
        self._embedder = embedder
        if self._embedder is None and self._config.semantic:
            self._embedder = load_onnx_embedder(
                os.environ.get("JIRO_WATCH_ONNX_MODEL"))

    @property
    def repo(self) -> WatchRepository:
        return self._repo

    @property
    def config(self) -> WatchConfig:
        return self._config

    # ------------------------------------------------------------------ rules

    async def create(
        self,
        kind: Any,
        target: str,
        *,
        owner_key_id: Optional[str],
        interval_seconds: Any = 3_600,
        platform: str = "",
        condition: str = "changed",
        alert: Optional[str] = "mcp",
        diff_mode: str = "text",
    ) -> WatchRule:
        try:
            resolved_kind = kind if isinstance(kind, WatchKind) else WatchKind(
                str(kind).lower())
        except ValueError as exc:
            raise WatchValidationError(
                f"unknown watch kind: {kind}") from exc

        cleaned = (target or "").strip()
        if not cleaned:
            raise WatchValidationError("target must not be empty")
        platform = (platform or "").strip().lower()
        if resolved_kind is WatchKind.URL:
            if not cleaned.lower().startswith(("http://", "https://")):
                raise WatchValidationError(
                    "a URL watch needs an http(s) target",
                    details={"target": cleaned[:120]})
        elif resolved_kind is WatchKind.SOCIAL and not platform:
            raise WatchValidationError(
                "a social watch needs --platform (e.g. reddit)")

        interval = parse_duration(interval_seconds)
        interval = max(self._config.min_interval_seconds,
                       min(interval, self._config.max_interval_seconds))
        condition = _validate_condition(condition)
        alert_spec = parse_alert(alert)
        mode = (diff_mode or "text").strip().lower()
        if mode not in ("text", "semantic"):
            raise WatchValidationError("diff_mode must be text or semantic")

        if await self._repo.count_rules(owner_key_id=owner_key_id) >= (
                self._config.max_rules):
            raise WatchConflict(
                f"watch rule limit reached ({self._config.max_rules})")

        now = self._clock()
        rule = WatchRule(
            id=new_rule_id(), owner_key_id=owner_key_id, kind=resolved_kind,
            target=cleaned, platform=platform, interval_seconds=interval,
            condition=condition, alert=alert_spec.normalized(),
            diff_mode=mode, enabled=True, next_check_at=now,
            created_at=now, updated_at=now,
        )
        stored = await self._repo.create(rule)
        log.info("watch rule created", extra={
            "rule_id": stored.id, "kind": stored.kind.value,
            "interval": stored.interval_seconds})
        return stored

    async def get(
        self, rule_id: str, *, owner_key_id: Optional[str]
    ) -> WatchRule:
        rule = await self._repo.get(rule_id, owner_key_id=owner_key_id)
        if rule is None:
            raise WatchNotFound(f"no such watch rule: {rule_id}")
        return rule

    async def list(
        self, *, owner_key_id: Optional[str], enabled: Optional[bool] = None,
        limit: int = 50,
    ) -> List[WatchRule]:
        return await self._repo.list_rules(
            owner_key_id=owner_key_id, enabled=enabled, limit=limit)

    async def remove(self, rule_id: str, *, owner_key_id: Optional[str]) -> bool:
        removed = await self._repo.delete(rule_id, owner_key_id=owner_key_id)
        if not removed:
            raise WatchNotFound(f"no such watch rule: {rule_id}")
        return True

    async def pause(self, rule_id: str, *,
                    owner_key_id: Optional[str]) -> WatchRule:
        await self.get(rule_id, owner_key_id=owner_key_id)
        updated = await self._repo.update(
            rule_id, owner_key_id=owner_key_id, enabled=False,
            next_check_at=None)
        if updated is None:  # pragma: no cover
            raise WatchNotFound(f"no such watch rule: {rule_id}")
        return updated

    async def resume(self, rule_id: str, *,
                     owner_key_id: Optional[str]) -> WatchRule:
        await self.get(rule_id, owner_key_id=owner_key_id)
        updated = await self._repo.update(
            rule_id, owner_key_id=owner_key_id, enabled=True,
            next_check_at=self._clock())
        if updated is None:  # pragma: no cover
            raise WatchNotFound(f"no such watch rule: {rule_id}")
        return updated

    # ----------------------------------------------------------------- checks

    async def check(
        self, rule_id: str, *, owner_key_id: Optional[str],
        force: bool = False,
    ) -> WatchCheck:
        rule = await self.get(rule_id, owner_key_id=owner_key_id)
        if not rule.enabled and not force:
            raise WatchConflict(
                f"watch rule is paused: {rule_id}",
                details={"rule_id": rule_id})
        now = self._clock()

        text = ""
        http_status: Optional[int] = None
        error: Optional[str] = None
        try:
            text, http_status, error = await self._read(rule)
        except Exception as exc:
            error = _safe_error(exc)

        if error is not None:
            check = WatchCheck(
                id=new_check_id(), rule_id=rule.id, checked_at=now,
                status=CheckStatus.ERROR, error=error,
                summary=f"check failed: {error}"[:500],
            )
            stored = await self._repo.add_check(check)
            await self._advance(rule, stored)
            event = await self._publish(rule, stored, WatchEventType.ERROR)
            await self._alerts.dispatch(rule, stored, event)
            return stored

        text = truncate(text, self._config.max_snapshot_chars)
        digest = canonical_hash(text)
        diff = None
        semantic = None
        status: CheckStatus
        changed = False
        matched = False
        summary = ""

        if not rule.last_hash:
            status = CheckStatus.BASELINE
            summary = f"baseline captured ({len(text)} chars)"
        elif digest == rule.last_hash:
            status = CheckStatus.UNCHANGED
            summary = "no change"
        else:
            changed = True
            diff = diff_text(
                rule.last_snapshot, text,
                max_chars=min(4_000, self._config.max_snapshot_chars))
            matched = condition_matches(rule.condition, text)
            if self._config.semantic or rule.diff_mode == "semantic":
                semantic, _ = semantic_similarity(
                    rule.last_snapshot, text, self._embedder)
            status = CheckStatus.CHANGED if matched else CheckStatus.UNCHANGED
            if matched:
                summary = (
                    f"{diff.added_words} words added, "
                    f"{diff.removed_words} removed")
                hint = first_difference(rule.last_snapshot, text)
                if hint:
                    summary = f"{summary}: {hint}"
            else:
                summary = (
                    "content changed but the alert condition did not match")

        check = WatchCheck(
            id=new_check_id(), rule_id=rule.id, checked_at=now,
            status=status, changed=changed, condition_matched=matched,
            alerted=status in (CheckStatus.CHANGED, CheckStatus.ERROR),
            summary=summary[:1_000],
            diff=(diff.unified if diff is not None else ""),
            added_words=(diff.added_words if diff is not None else 0),
            removed_words=(diff.removed_words if diff is not None else 0),
            http_status=http_status, snapshot_hash=digest,
            semantic_similarity=semantic,
        )
        stored = await self._repo.add_check(check)
        await self._advance(rule, stored, snapshot=text)
        if status is CheckStatus.CHANGED:
            event = await self._publish(rule, stored, WatchEventType.CHANGED)
            await self._alerts.dispatch(rule, stored, event)
        return stored

    async def run_due(self, *, limit: int = 20) -> List[WatchCheck]:
        """Claim and check every rule whose next check is due."""
        now = self._clock()
        rules = await self._repo.due(now=now, limit=limit)
        if not rules:
            return []
        semaphore = asyncio.Semaphore(self._config.max_concurrent_checks)

        async def run(rule: WatchRule) -> Optional[WatchCheck]:
            async with semaphore:
                claimed = await self._repo.claim(
                    rule.id, now=now,
                    next_check_at=now + rule.interval_seconds)
                if not claimed:
                    return None
                try:
                    return await self.check(
                        rule.id, owner_key_id=rule.owner_key_id, force=True)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.warning("watch check failed", extra={
                        "rule_id": rule.id, "error": _safe_error(exc)})
                    return None

        results = await asyncio.gather(
            *(run(rule) for rule in rules), return_exceptions=True)
        return [item for item in results if isinstance(item, WatchCheck)]

    async def prune_history(self) -> int:
        cutoff = self._clock() - (self._config.history_days * 86_400)
        return await self._repo.prune(before=cutoff)

    async def history(
        self, rule_id: str, *, owner_key_id: Optional[str],
        last_seconds: Optional[float] = None, limit: int = 200,
    ) -> List[WatchCheck]:
        since = None
        if last_seconds is not None:
            since = self._clock() - max(0.0, float(last_seconds))
        return await self._repo.history(
            rule_id, owner_key_id=owner_key_id, since=since, limit=limit)

    async def events_since(
        self, *, owner_key_id: Optional[str], after: Optional[float] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        events = await self._repo.events_since(
            owner_key_id=owner_key_id, after=after, limit=limit)
        return [event.to_dict() for event in events]

    # --------------------------------------------------------------- internal

    async def _read(
        self, rule: WatchRule
    ) -> tuple[str, Optional[int], Optional[str]]:
        if rule.kind is WatchKind.URL:
            if self._fetch is None:
                return "", None, "no fetcher configured"
            payload = await self._fetch(rule.target)
            status = str(payload.get("status") or "extracted").lower()
            text = (payload.get("text") or payload.get("content")
                    or payload.get("markdown") or "")
            http_status = payload.get("http_status") or payload.get(
                "status_code")
            if not text and status not in ("extracted", "ok", "success"):
                return "", http_status, f"fetch failed: {status}"
            return text, http_status, None

        if self._search is None:
            return "", None, "no search adapter configured"
        query = rule.target
        if rule.kind is WatchKind.SOCIAL and rule.platform:
            domain = _PLATFORM_DOMAINS.get(rule.platform)
            if not domain:
                domain = (rule.platform if "." in rule.platform
                          else f"{rule.platform}.com")
            query = f"{query} site:{domain}"
        results = await self._search(query, rule.owner_key_id)
        lines: List[str] = []
        for item in results[:20]:
            title = str(item.get("title") or "")
            link = str(item.get("link") or item.get("url") or "")
            snippet = str(item.get("snippet") or item.get("description") or "")
            line = " | ".join(part for part in (title, link, snippet) if part)
            if line:
                lines.append(line)
        lines.sort()
        return "\n".join(lines), None, None

    async def _advance(
        self, rule: WatchRule, check: WatchCheck, *,
        snapshot: Optional[str] = None,
    ) -> None:
        fields: Dict[str, Any] = {
            "last_checked_at": check.checked_at,
            "next_check_at": self._clock() + rule.interval_seconds,
        }
        # An error keeps the last good baseline: a transient 503 must not make
        # the next successful check look like a change from nothing.
        if snapshot is not None:
            fields["last_hash"] = check.snapshot_hash
            fields["last_snapshot"] = snapshot
        await self._repo.update(
            rule.id, owner_key_id=rule.owner_key_id, **fields)

    async def _publish(
        self, rule: WatchRule, check: WatchCheck, event_type: WatchEventType
    ) -> WatchEvent:
        ts = self._clock()
        event = WatchEvent(
            rule_id=rule.id, owner_key_id=rule.owner_key_id,
            type=event_type.value, ts=ts,
            payload={
                "rule_id": rule.id,
                "kind": rule.kind.value,
                "target": rule.target,
                "platform": rule.platform,
                "check_id": check.id,
                "status": check.status.value,
                "summary": check.summary,
                "added_words": check.added_words,
                "removed_words": check.removed_words,
                "diff": truncate(check.diff, 2_000),
            },
        )
        stored = await self._repo.add_event(event)
        log.info("watch event published", extra={
            "rule_id": rule.id, "type": event.type, "ts": ts})
        return stored


__all__ = [
    "FetchFn",
    "SearchFn",
    "WatchManager",
    "condition_matches",
    "parse_duration",
]
