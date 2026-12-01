"""MCP events extension (``io.modelcontextprotocol/events``).

Events are the durable records the runtime writes to ``task_events`` plus the
proactive alerts the watch subsystem writes to ``watch_events``. The extension
is deliberately stateless:

* ``events/list``      - supported event types and polling guidance
* ``events/poll``      - events after a cursor (task-scoped or owner-scoped)
* ``events/stream``    - long-poll variant of ``poll`` with a bounded wait
* ``events/subscribe`` - returns a client-side subscription descriptor

A subscription is a cursor plus a filter. The server stores nothing, so a
reconnect is just another ``events/poll`` with the last cursor.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any, Dict, List, Mapping, Optional

from jiro.runtime.types import EventType, TaskEvent

from . import extensions
from .protocol import INVALID_PARAMS, LIST_TTL_MS

_EXTENSION_ID = extensions.EVENTS

_MAX_WAIT_MS = 30_000
_DEFAULT_LIMIT = 50
_MAX_LIMIT = 200

#: Events published by the watch subsystem. They live in ``watch_events``, not
#: ``task_events``, because they are not tied to a task lifecycle.
WATCH_EVENT_TYPES = ("watch.changed", "watch.error")


def register() -> None:
    extensions.register(_EXTENSION_ID, {
        "poll": True,
        "stream": True,
        "streamMode": "long-poll",
        "subscribe": True,
    })


def _invalid(message: str, **data: Any):
    from .server import MCPError

    return MCPError(INVALID_PARAMS, message, data=data or None)


def _event_payload(event: TaskEvent) -> Dict[str, Any]:
    return {
        "taskId": event.task_id,
        "type": event.type.value,
        "ts": event.ts,
        "cursor": f"{event.ts:.6f}",
        "attempt": event.attempt,
        "metadata": dict(event.metadata),
    }


def _limit(params: Mapping[str, Any]) -> int:
    raw = params.get("limit", _DEFAULT_LIMIT)
    try:
        limit = int(raw)
    except (TypeError, ValueError):
        raise _invalid("'limit' must be an integer")
    if limit < 1 or limit > _MAX_LIMIT:
        raise _invalid(f"'limit' must be between 1 and {_MAX_LIMIT}")
    return limit


def _after(params: Mapping[str, Any]) -> Optional[float]:
    raw = params.get("after", params.get("cursor"))
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        raise _invalid("'after' must be a numeric cursor")


async def _watch_events(
    server: Any, params: Mapping[str, Any], *, limit: int,
    after: Optional[float],
) -> List[Dict[str, Any]]:
    """Watch alerts for the owner-wide stream, never for a task filter."""
    watch = getattr(server, "watch", None)
    if watch is None:
        return []
    if params.get("taskId", params.get("task_id")) is not None:
        return []
    try:
        return await watch.events_since(
            owner_key_id=getattr(server, "task_owner", None),
            after=after, limit=limit,
        )
    except Exception:  # watch is best effort; task events still flow
        return []


async def _collect(server: Any, params: Mapping[str, Any]) -> List[Dict[str, Any]]:
    runtime = server.runtime
    if runtime is None:
        raise _invalid("durable task runtime is not initialised")
    owner = server.task_owner
    limit = _limit(params)
    after = _after(params)
    task_id = params.get("taskId", params.get("task_id"))

    if task_id is not None:
        if not isinstance(task_id, str) or not task_id.strip():
            raise _invalid("'taskId' must be a non-empty string")
        records = [await runtime.get(task_id.strip(), owner_key_id=owner)]
    else:
        records = await runtime.list(owner_key_id=owner, limit=min(limit, 20))

    events: List[TaskEvent] = []
    for record in records:
        events.extend(await runtime.events(
            record.id, owner_key_id=owner, limit=limit))
    events.sort(key=lambda event: event.ts)
    if after is not None:
        events = [event for event in events if event.ts > after]
    payloads: List[Dict[str, Any]] = [_event_payload(event) for event in events]
    payloads.extend(await _watch_events(
        server, params, limit=limit, after=after))
    payloads.sort(key=lambda item: (item.get("ts") or 0.0,
                                    item.get("eventId") or ""))
    return payloads[:limit]


def _envelope(events: List[Dict[str, Any]]) -> Dict[str, Any]:
    cursor = events[-1]["cursor"] if events else None
    return {
        "events": events,
        "nextCursor": cursor,
        "hasMore": len(events) > 0,
        "ttlMs": 0,
        "cacheScope": "private",
    }


async def handle(server: Any, method: str, params: Mapping[str, Any]) -> Dict[str, Any]:
    if method == "events/list":
        return {
            "eventTypes": [event.value for event in EventType]
                          + list(WATCH_EVENT_TYPES),
            "methods": ["events/poll", "events/stream", "events/subscribe"],
            "streamMode": "long-poll",
            "maxWaitMs": _MAX_WAIT_MS,
            "watchEventTypes": list(WATCH_EVENT_TYPES),
            "ttlMs": LIST_TTL_MS,
            "cacheScope": "public",
        }

    if method == "events/poll":
        return _envelope(await _collect(server, params))

    if method == "events/stream":
        raw_wait = params.get("waitMs", 0)
        try:
            wait_ms = int(raw_wait)
        except (TypeError, ValueError):
            raise _invalid("'waitMs' must be an integer")
        wait_ms = max(0, min(wait_ms, _MAX_WAIT_MS))
        deadline = time.monotonic() + (wait_ms / 1000.0)
        while True:
            events = await _collect(server, params)
            if events or time.monotonic() >= deadline:
                payload = _envelope(events)
                payload["waitedMs"] = wait_ms
                return payload
            await asyncio.sleep(min(0.2, max(0.0, deadline - time.monotonic())))

    if method == "events/subscribe":
        types = params.get("types")
        if types is not None:
            if not isinstance(types, list) or not all(isinstance(t, str) for t in types):
                raise _invalid("'types' must be an array of event type strings")
            known = {event.value for event in EventType} | set(WATCH_EVENT_TYPES)
            unknown = sorted(set(types) - known)
            if unknown:
                raise _invalid("unknown event types", unknown=unknown)
        task_id = params.get("taskId", params.get("task_id"))
        if task_id is not None:
            if not isinstance(task_id, str) or not task_id.strip():
                raise _invalid("'taskId' must be a non-empty string")
            await server.runtime.get(task_id.strip(), owner_key_id=server.task_owner)
        after = _after(params)
        return {
            "subscriptionId": f"sub_{uuid.uuid4().hex}",
            "transport": "poll",
            "pollAfterMs": 1000,
            "types": types or ([event.value for event in EventType]
                               + list(WATCH_EVENT_TYPES)),
            "taskId": task_id,
            "cursor": None if after is None else f"{after:.6f}",
            "ttlMs": 0,
            "cacheScope": "private",
        }

    raise _invalid(f"unsupported events method: {method}")
