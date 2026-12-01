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

from typing import Any, Dict, Mapping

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


async def handle(server: Any, method: str, params: Mapping[str, Any]) -> Dict[str, Any]:
    runtime = server.runtime
    if runtime is None:
        raise _invalid("durable task runtime is not initialised")
    owner = server.task_owner

    if method == "tasks/get":
        record = await runtime.get(_require_task_id(params), owner_key_id=owner)
        include_result = params.get("includeResult", True) is not False
        return task_payload(record, include_result=include_result)

    if method == "tasks/cancel":
        record = await runtime.cancel(_require_task_id(params), owner_key_id=owner)
        payload = task_payload(record, include_result=False)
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
        # Jiro's handlers do not issue MRTR input requests yet, so there is
        # nothing to resolve. Echo the count instead of pretending otherwise.
        payload["inputResponsesAccepted"] = len(responses)
        payload["pendingInputRequests"] = 0
        payload["_meta"] = {"ttlMs": LIST_TTL_MS}
        return payload

    raise _invalid(f"unsupported tasks method: {method}")
