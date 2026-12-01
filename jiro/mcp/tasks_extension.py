"""MCP tasks extension (``io.modelcontextprotocol/tasks``).

The durable runtime already stores tasks, attempts and lifecycle events. This
module exposes them through the extension methods rather than inventing a
second task store:

* ``tasks/get``    - current status (and result when terminal)
* ``tasks/update`` - record MRTR ``inputResponses`` for a task
* ``tasks/cancel`` - request cancellation

Ownership is always enforced by :class:`jiro.runtime.TaskRuntime`; a task
submitted by another owner looks identical to a missing one.
"""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

from jiro.runtime.types import TaskRecord, TaskState, to_iso

from . import extensions
from .protocol import INVALID_PARAMS, LIST_TTL_MS

_EXTENSION_ID = extensions.TASKS

#: Jiro lifecycle states -> MCP task statuses.
_STATUS = {
    TaskState.QUEUED: "working",
    TaskState.RUNNING: "working",
    TaskState.RETRY_WAIT: "working",
    TaskState.SUCCEEDED: "completed",
    TaskState.FAILED: "failed",
    TaskState.CANCELLED: "cancelled",
}


def register() -> None:
    extensions.register(_EXTENSION_ID, {
        "get": True,
        "update": True,
        "cancel": True,
        "inputResponses": True,
    })


def _invalid(message: str, **data: Any):
    from .server import MCPError

    return MCPError(INVALID_PARAMS, message, data=data or None)


def _require_task_id(params: Mapping[str, Any]) -> str:
    task_id = params.get("taskId", params.get("task_id"))
    if not isinstance(task_id, str) or not task_id.strip():
        raise _invalid("'taskId' must be a non-empty string")
    return task_id.strip()


def task_payload(record: TaskRecord, *, include_result: bool = True) -> Dict[str, Any]:
    """Render a runtime record as an MCP task object."""
    status = _STATUS.get(record.state, "working")
    payload: Dict[str, Any] = {
        "taskId": record.id,
        "status": status,
        "statusMessage": record.error_message or "",
        "createdAt": to_iso(record.created_at),
        "lastUpdatedAt": to_iso(record.updated_at),
        "ttl": None,
        "pollInterval": 1000,
        "attempts": record.attempts,
        "maxAttempts": record.limits.max_attempts,
        "cancelRequested": record.cancel_requested,
        "taskType": record.type,
    }
    if status == "completed" and include_result:
        payload["result"] = record.result
    if status == "failed":
        payload["error"] = {
            "code": record.error_code,
            "message": record.error_message,
        }
    return payload


async def _thread_payload(
    server: Any, record: TaskRecord
) -> Optional[Dict[str, Any]]:
    """Thread status for a ``research.thread`` task, if applicable."""
    from jiro.threads.app import THREAD_TASK_TYPE

    threads = getattr(server, "threads", None)
    if threads is None or record.type != THREAD_TASK_TYPE:
        return None
    thread_id = (record.input or {}).get("thread_id")
    if not thread_id:
        return None
    try:
        return await threads.status(thread_id, owner_key_id=record.owner_key_id)
    except Exception:
        return None


def _instructions(params: Mapping[str, Any]) -> list[tuple[str, Optional[str]]]:
    """Extract steering instructions from ``tasks/update`` params.

    Accepts the extension's ``inputResponses`` array (strings or objects with
    ``instruction``/``text`` and an optional ``action``) and the convenience
    top-level ``instruction``/``action`` pair.
    """
    found: list[tuple[str, Optional[str]]] = []
    responses = params.get("inputResponses")
    if isinstance(responses, list):
        for item in responses:
            if isinstance(item, str) and item.strip():
                found.append((item.strip(), None))
            elif isinstance(item, Mapping):
                text = item.get("instruction") or item.get("text")
                if isinstance(text, str) and text.strip():
                    action = item.get("action")
                    found.append((
                        text.strip(),
                        action if isinstance(action, str) else None,
                    ))
    instruction = params.get("instruction")
    if isinstance(instruction, str) and instruction.strip():
        action = params.get("action")
        found.append((
            instruction.strip(), action if isinstance(action, str) else None,
        ))
    return found


async def _steer_thread(
    server: Any, record: TaskRecord,
    instructions: list[tuple[str, Optional[str]]],
) -> list[Dict[str, Any]]:
    from jiro.threads.app import THREAD_TASK_TYPE

    threads = getattr(server, "threads", None)
    if threads is None or record.type != THREAD_TASK_TYPE or not instructions:
        return []
    thread_id = (record.input or {}).get("thread_id")
    if not thread_id:
        return []
    accepted: list[Dict[str, Any]] = []
    for text, action in instructions:
        accepted.append(await threads.steer(
            thread_id, text, owner_key_id=record.owner_key_id, action=action))
    return accepted


async def handle(server: Any, method: str, params: Mapping[str, Any]) -> Dict[str, Any]:
    runtime = server.runtime
    if runtime is None:
        raise _invalid("durable task runtime is not initialised")
    owner = server.task_owner

    if method == "tasks/get":
        record = await runtime.get(_require_task_id(params), owner_key_id=owner)
        include_result = params.get("includeResult", True) is not False
        payload = task_payload(record, include_result=include_result)
        thread = await _thread_payload(server, record)
        if thread is not None:
            payload["thread"] = thread
            payload["threadId"] = thread.get("thread_id")
            payload["statusMessage"] = thread.get("stage") or payload["statusMessage"]
        return payload

    if method == "tasks/cancel":
        from jiro.threads.app import THREAD_TASK_TYPE

        record = await runtime.get(_require_task_id(params), owner_key_id=owner)
        threads = getattr(server, "threads", None)
        thread_id = (record.input or {}).get("thread_id")
        if (threads is not None and thread_id
                and record.type == THREAD_TASK_TYPE):
            try:
                # The manager cancels the runtime task as part of its own
                # terminal transition. Cancelling the attempt twice would
                # interrupt the worker while it records the first cancellation.
                await threads.cancel(thread_id, owner_key_id=owner)
            except Exception:
                pass
        record = await runtime.get(record.id, owner_key_id=owner)
        if not record.is_terminal and not record.cancel_requested:
            record = await runtime.cancel(record.id, owner_key_id=owner)
        payload = task_payload(record, include_result=False)
        thread = await _thread_payload(server, record)
        if thread is not None:
            payload["thread"] = thread
            payload["threadId"] = thread.get("thread_id")
        if not record.is_terminal:
            payload["statusMessage"] = (
                "cancellation requested; the task stops once its handler unwinds"
            )
        return payload

    if method == "tasks/update":
        task_id = _require_task_id(params)
        responses = params.get("inputResponses")
        if responses is None:
            responses = []
        if not isinstance(responses, list):
            raise _invalid("'inputResponses' must be an array")
        record = await runtime.get(task_id, owner_key_id=owner)
        payload = task_payload(record)
        steering = await _steer_thread(server, record, _instructions(params))
        if steering:
            payload["steering"] = steering
            payload["thread"] = await _thread_payload(server, record)
        else:
            # Jiro's non-thread handlers do not issue MRTR input requests yet,
            # so there is nothing to resolve. Echo the count instead of
            # pretending otherwise.
            payload["inputResponsesAccepted"] = len(responses)
            payload["pendingInputRequests"] = 0
        payload["_meta"] = {"ttlMs": LIST_TTL_MS}
        return payload

    raise _invalid(f"unsupported tasks method: {method}")
