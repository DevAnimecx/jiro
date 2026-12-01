"""The research thread state machine.

Lifecycle::

    queued -> planning -> executing -> validating -> synthesizing -> completed
                    |            |
                    +-> paused <-+         (resumable)
                    +-> cancelled          (terminal)
                    +-> failed             (terminal)

Every stage writes its outcome before the next one starts. A restart therefore
loses at most the subtasks that were in flight, and those are retried from the
node table rather than from the beginning.

The manager is transport-free and dependency-injected. ``search``, ``fetch`` and
the clock are callables so tests can drive the whole machine offline and
deterministically.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
import uuid
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from jiro.db import Database
from jiro.log import get_logger
from jiro.research.models import ResearchPlan, ResearchRequest, normalize_request
from jiro.research.planner import DeterministicPlanner
from jiro.threads.config import ThreadConfig
from jiro.threads.errors import (
    ThreadCancelled,
    ThreadConflict,
    ThreadNotFound,
    ThreadPaused,
    ThreadValidationError,
)
from jiro.threads.state import ThreadRepository
from jiro.threads.steer import (
    SteeringIntent,
    normalise_instruction,
    parse_action,
)
from jiro.threads.types import (
    NodeKind,
    NodeStatus,
    SteeringAction,
    SteeringRecord,
    ThreadNode,
    ThreadRecord,
    ThreadState,
    new_node_id,
    new_steering_id,
    new_thread_id,
)

log = get_logger("jiro.threads.manager")

SearchFn = Callable[[str, Optional[str]], Awaitable[List[Dict[str, Any]]]]
FetchFn = Callable[[str], Awaitable[Dict[str, Any]]]

#: How much of one fetched page is quoted in the answer. Enough to be useful,
#: small enough that a 12-source report stays inside the token budget.
_EXCERPT_CHARS = 700
_MAX_CITATIONS = 40
_MAX_STEERING_NOTES = 50


def _as_dict(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            return dict(dump())
        except Exception:  # pragma: no cover - defensive
            return {}
    return {}


def _collapse(text: str, limit: int) -> str:
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(0, limit - 1)].rstrip() + "…"


def _safe_error(exc: BaseException) -> str:
    """A short, non-secret error string safe to persist and return."""
    name = type(exc).__name__
    message = str(exc).strip().replace("\n", " ")[:300]
    return f"{name}: {message}" if message else name


class ThreadManager:
    """Creates, drives, steers and resumes research threads."""

    def __init__(
        self,
        db: Database,
        *,
        repo: Optional[ThreadRepository] = None,
        config: Optional[ThreadConfig] = None,
        planner: Any = None,
        search: Optional[SearchFn] = None,
        fetch: Optional[FetchFn] = None,
        clock: Callable[[], float] = time.time,
        runtime: Any = None,
        instance_id: Optional[str] = None,
    ) -> None:
        self._db = db
        self._config = config or ThreadConfig()
        self._repo = repo or ThreadRepository(db, clock=clock)
        self._planner = planner or DeterministicPlanner()
        self._search = search
        self._fetch = fetch
        self._clock = clock
        self._runtime = runtime
        self._instance_id = instance_id or (
            f"{os.getpid()}-{uuid.uuid4().hex[:6]}")
        self._steering_lock = asyncio.Lock()

    # ------------------------------------------------------------ lifecycle

    @property
    def config(self) -> ThreadConfig:
        return self._config

    @property
    def repo(self) -> ThreadRepository:
        return self._repo

    @property
    def runtime(self) -> Any:
        return self._runtime

    def bind_runtime(self, runtime: Any) -> None:
        """Attach the durable runtime after it has been constructed.

        The MCP server builds its runtime after the manager (the manager is a
        handler dependency), so binding is a separate step rather than a
        constructor cycle.
        """
        self._runtime = runtime

    async def create(
        self,
        question: str,
        *,
        owner_key_id: Optional[str] = None,
        request: Optional[Dict[str, Any]] = None,
        token_budget: Optional[int] = None,
        start: bool = True,
    ) -> ThreadRecord:
        """Persist a thread, then optionally submit it for execution."""
        payload = dict(request or {})
        payload["question"] = question
        try:
            normalised: ResearchRequest = normalize_request(payload)
        except Exception as exc:
            raise ThreadValidationError(
                str(exc), details={"question": str(question)[:200]}) from exc

        now = self._clock()
        budget = self._config.default_token_budget
        if token_budget is not None:
            if isinstance(token_budget, bool) or not isinstance(token_budget, int):
                raise ThreadValidationError("token_budget must be an integer")
            budget = max(1_000, min(token_budget, self._config.max_token_budget))

        record = ThreadRecord(
            id=new_thread_id(),
            owner_key_id=owner_key_id,
            question=normalised.question,
            request=normalised.to_dict(),
            state=ThreadState.QUEUED,
            stage="plan",
            token_budget=budget,
            resume_on_start=self._config.resume_on_start,
            created_at=now,
            updated_at=now,
        )
        stored = await self._repo.create(record)
        log.info("thread created", extra={
            "thread_id": stored.id, "owner": owner_key_id,
            "budget": budget})
        if start and self._config.auto_start:
            return await self.start(stored.id, owner_key_id=owner_key_id)
        return stored

    async def start(
        self, thread_id: str, *, owner_key_id: Optional[str]
    ) -> ThreadRecord:
        """Submit the thread to the durable runtime, or leave it queued.

        Without a runtime the thread stays ``queued``; the CLI then drives it
        in-process. Submitting twice is a no-op while the previous runtime task
        is still live.
        """
        record = await self._require(thread_id, owner_key_id)
        if record.is_terminal:
            raise ThreadConflict(
                f"thread is already {record.state.value}",
                details={"thread_id": thread_id, "state": record.state.value})
        if self._runtime is None:
            return record

        if record.runtime_task_id:
            try:
                existing = await self._runtime.get(
                    record.runtime_task_id, owner_key_id=owner_key_id)
                if not existing.is_terminal:
                    return record
            except Exception:
                # A missing task is not fatal: submit a fresh one below.
                pass

        # Ask for an attempt budget that covers a full thread, but never above
        # the runtime's configured ceiling: `resolve_limits` rejects an
        # oversized request rather than clamping it.
        attempt_timeout = max(self._config.stage_timeout_seconds * 4, 120.0)
        max_attempts = 2
        runtime_config = getattr(self._runtime, "config", None)
        if runtime_config is not None:
            attempt_timeout = min(
                attempt_timeout,
                float(getattr(runtime_config, "max_attempt_timeout",
                              attempt_timeout)))
            max_attempts = min(
                max_attempts,
                int(getattr(runtime_config, "max_max_attempts", max_attempts)))
        task = await self._runtime.submit(
            "research.thread",
            {"thread_id": thread_id},
            owner_key_id=owner_key_id,
            limits={
                "attempt_timeout_seconds": max(1.0, attempt_timeout),
                "max_attempts": max(1, max_attempts),
            },
        )
        updated = await self._repo.update(
            thread_id, owner_key_id=owner_key_id,
            runtime_task_id=task.id, state=ThreadState.QUEUED,
        )
        log.info("thread submitted", extra={
            "thread_id": thread_id, "task_id": task.id})
        return updated or record

    async def get(
        self, thread_id: str, *, owner_key_id: Optional[str]
    ) -> ThreadRecord:
        return await self._require(thread_id, owner_key_id)

    async def status(
        self, thread_id: str, *, owner_key_id: Optional[str]
    ) -> Dict[str, Any]:
        record = await self._require(thread_id, owner_key_id)
        nodes = await self._repo.list_nodes(thread_id, owner_key_id=owner_key_id)
        payload = record.to_status(nodes)
        payload["steering"] = [
            item.to_dict()
            for item in await self._repo.list_steering(
                thread_id, owner_key_id=owner_key_id, limit=20)
        ]
        return payload

    async def result(
        self, thread_id: str, *, owner_key_id: Optional[str]
    ) -> Dict[str, Any]:
        record = await self._require(thread_id, owner_key_id)
        nodes = await self._repo.list_nodes(thread_id, owner_key_id=owner_key_id)
        return record.to_result(nodes)

    async def list(
        self, *, owner_key_id: Optional[str],
        states: Sequence[ThreadState] = (), limit: int = 50,
    ) -> List[ThreadRecord]:
        return await self._repo.list_threads(
            owner_key_id=owner_key_id, states=states, limit=limit)

    # -------------------------------------------------------------- control

    async def steer(
        self, thread_id: str, instruction: str, *,
        owner_key_id: Optional[str], action: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Accept a mid-flight instruction.

        The instruction is durable before this returns. A running thread applies
        it at the next node boundary; a paused thread applies it on resume.
        """
        record = await self._require(thread_id, owner_key_id)
        if record.is_terminal:
            raise ThreadConflict(
                f"thread is already {record.state.value}",
                details={"thread_id": thread_id, "state": record.state.value})

        cleaned = normalise_instruction(
            instruction, max_chars=self._config.max_instruction_chars)
        intent = parse_action(action, cleaned)
        pending = await self._repo.count_pending_steering(
            thread_id, owner_key_id=owner_key_id)
        if pending >= self._config.max_pending_steering:
            raise ThreadConflict(
                "too many instructions are already waiting for this thread",
                details={"pending": pending,
                         "max": self._config.max_pending_steering})

        now = self._clock()
        # A pause or cancel instruction is executed by this method, not at the
        # next node boundary. Marking it applied stops a resume from replaying
        # it and pausing the thread a second time.
        control_now = intent.action in (
            SteeringAction.PAUSE, SteeringAction.CANCEL)
        stored = await self._repo.add_steering(SteeringRecord(
            id=new_steering_id(), thread_id=thread_id, instruction=cleaned,
            action=intent.action, value=intent.value, applied=control_now,
            created_at=now, applied_at=now if control_now else None))
        log.info("thread steered", extra={
            "thread_id": thread_id, "action": intent.action.value})

        if intent.action == SteeringAction.PAUSE:
            await self.pause(thread_id, owner_key_id=owner_key_id)
        elif intent.action == SteeringAction.CANCEL:
            await self.cancel(thread_id, owner_key_id=owner_key_id)
        return {
            "accepted": True,
            "thread_id": thread_id,
            "instruction_id": stored.id,
            "action": intent.action.value,
            "value": intent.value,
            "pending": pending + 1,
            "state": (await self._require(thread_id, owner_key_id)).state.value,
        }

    async def pause(
        self, thread_id: str, *, owner_key_id: Optional[str],
        resume_on_start: bool = False,
    ) -> ThreadRecord:
        """Stop at the next boundary, keeping the plan and completed nodes.

        This is deliberately not ``cancel``: a paused thread is the input to
        ``resume`` and to the restart-resume pass. ``resume_on_start`` is opt-in
        because a deliberate pause should normally stay paused.
        """
        record = await self._require(thread_id, owner_key_id)
        if record.is_terminal:
            raise ThreadConflict(
                f"thread is already {record.state.value}",
                details={"thread_id": thread_id, "state": record.state.value})
        updated = await self._repo.update(
            thread_id, owner_key_id=owner_key_id,
            state=ThreadState.PAUSED, stage="paused", pause_requested=True,
            resume_on_start=resume_on_start, stop_requested=False,
        )
        log.info("thread paused", extra={"thread_id": thread_id})
        return updated or record

    async def resume(
        self, thread_id: str, *, owner_key_id: Optional[str],
        force: bool = False,
    ) -> ThreadRecord:
        """Put a paused thread back on the queue and submit it again."""
        record = await self._require(thread_id, owner_key_id)
        if record.state not in (ThreadState.PAUSED, ThreadState.QUEUED):
            raise ThreadConflict(
                f"cannot resume a {record.state.value} thread",
                details={"thread_id": thread_id, "state": record.state.value})
        if not force and record.lease_is_live(self._clock()):
            raise ThreadConflict(
                "thread is still being driven by another process",
                details={"thread_id": thread_id})
        updated = await self._repo.update(
            thread_id, owner_key_id=owner_key_id,
            state=ThreadState.QUEUED, stage="resume", pause_requested=False,
            stop_requested=False, resume_on_start=False,
            lease_owner=None, lease_expires_at=None,
        )
        if updated is None:  # pragma: no cover - the row was just read
            raise ThreadNotFound(f"no such thread: {thread_id}")
        log.info("thread resumed", extra={"thread_id": thread_id})
        return await self.start(thread_id, owner_key_id=owner_key_id)

    async def cancel(
        self, thread_id: str, *, owner_key_id: Optional[str]
    ) -> ThreadRecord:
        """Terminal stop. Completed node results are kept for inspection."""
        record = await self._require(thread_id, owner_key_id)
        if record.state == ThreadState.CANCELLED:
            return record
        now = self._clock()
        updated = await self._repo.update(
            thread_id, owner_key_id=owner_key_id,
            state=ThreadState.CANCELLED, stage="cancelled",
            cancel_requested=True, pause_requested=False, stop_requested=False,
            resume_on_start=False, completed_at=now,
        )
        await self._repo.skip_unfinished_nodes(
            thread_id, owner_key_id=owner_key_id)
        if self._runtime is not None and record.runtime_task_id:
            try:
                await self._runtime.cancel(
                    record.runtime_task_id, owner_key_id=owner_key_id)
            except Exception as exc:  # pragma: no cover - best effort
                log.debug("runtime cancel failed", extra={
                    "thread_id": thread_id, "error": _safe_error(exc)})
        log.info("thread cancelled", extra={"thread_id": thread_id})
        return updated or record

    async def startup(self) -> List[str]:
        """Resume threads left unfinished by a previous process.

        Called once after the durable runtime is running. Under the default
        single-writer assumption, a lease held by a different instance is stale
        by definition; a multi-process deployment sets
        ``threads.assume_exclusive_on_start: false`` and lets the lease expire
        instead.
        """
        if not self._config.resume_on_start:
            return []
        if self._config.assume_exclusive_on_start:
            cleared = await self._repo.clear_foreign_leases(
                prefix=self._instance_id)
            if cleared:
                log.info("cleared stale thread leases", extra={"count": cleared})
        return await self.resume_incomplete(force=True)

    async def resume_incomplete(
        self, *, limit: int = 50, force: bool = False,
        include_paused: bool = True,
    ) -> List[str]:
        """Restart work that a process death left unfinished.

        Runtime-backed tasks are normally recovered by the runtime itself; this
        pass handles the two cases the runtime cannot: a paused thread that
        opted into auto-resume, and a thread whose runtime task already reached
        a terminal state while the thread did not.

        The periodic sweep passes ``include_paused=False``: a user who paused a
        thread should not see it restart 30 seconds later. Startup passes
        ``True``, which is how ``jiro thread kill`` survives a restart.
        """
        resumed: List[str] = []
        for record in await self._repo.resumable(
                now=self._clock(), limit=limit,
                include_paused=include_paused):
            if not force and record.lease_is_live(self._clock()):
                continue
            if self._runtime is not None and record.runtime_task_id:
                try:
                    task = await self._runtime.get(
                        record.runtime_task_id,
                        owner_key_id=record.owner_key_id)
                    if not task.is_terminal:
                        continue
                except Exception:
                    pass
            try:
                await self.resume(
                    record.id, owner_key_id=record.owner_key_id, force=True)
                resumed.append(record.id)
            except Exception as exc:
                log.warning("thread resume failed", extra={
                    "thread_id": record.id, "error": _safe_error(exc)})
        if resumed:
            log.info("threads resumed after restart", extra={
                "count": len(resumed), "ids": resumed[:20]})
        return resumed

    # ------------------------------------------------------------- execution

    async def run(
        self, thread_id: str, *, owner_key_id: Optional[str],
        ctx: Any = None,
    ) -> Dict[str, Any]:
        """Drive a thread until it stops, completes or fails.

        Safe to call concurrently: the lease decides which caller proceeds and
        every other caller gets the current status back with
        ``already_running=True``.
        """
        record = await self._require(thread_id, owner_key_id)
        if record.is_terminal:
            nodes = await self._repo.list_nodes(
                thread_id, owner_key_id=owner_key_id)
            return record.to_result(nodes)

        lease_owner = f"{self._instance_id}:{uuid.uuid4().hex[:8]}"
        if not await self._repo.claim(
            thread_id, owner_key_id=owner_key_id, lease_owner=lease_owner,
            ttl=self._config.lease_ttl_seconds, now=self._clock(),
        ):
            nodes = await self._repo.list_nodes(
                thread_id, owner_key_id=owner_key_id)
            payload = record.to_status(nodes)
            payload["already_running"] = True
            return payload

        heartbeat = asyncio.create_task(
            self._heartbeat(thread_id, lease_owner))
        try:
            return await self._drive(record, lease_owner, ctx)
        except ThreadPaused:
            await self._repo.update(
                thread_id, owner_key_id=owner_key_id,
                state=ThreadState.PAUSED, stage="paused",
                pause_requested=False,
            )
            return await self._snapshot(thread_id, owner_key_id)
        except ThreadCancelled:
            await self._repo.update(
                thread_id, owner_key_id=owner_key_id,
                state=ThreadState.CANCELLED, stage="cancelled",
                cancel_requested=False, completed_at=self._clock(),
            )
            await self._repo.skip_unfinished_nodes(
                thread_id, owner_key_id=owner_key_id)
            return await self._snapshot(thread_id, owner_key_id)
        except asyncio.CancelledError:
            # Shutdown or an outer cancellation: keep the thread resumable
            # unless a caller explicitly cancelled it first.
            fresh = await self._repo.get(thread_id, owner_key_id=owner_key_id)
            if fresh is not None and not fresh.cancel_requested:
                await self._repo.update(
                    thread_id, owner_key_id=owner_key_id,
                    state=ThreadState.PAUSED, stage="interrupted",
                    resume_on_start=True,
                )
            raise
        except ThreadValidationError:
            raise
        except Exception as exc:
            log.exception("thread failed", extra={"thread_id": thread_id})
            await self._repo.update(
                thread_id, owner_key_id=owner_key_id,
                state=ThreadState.FAILED, stage="failed",
                error_code="thread_failed", error_message=_safe_error(exc),
                completed_at=self._clock(),
            )
            return await self._snapshot(thread_id, owner_key_id)
        finally:
            heartbeat.cancel()
            try:
                await heartbeat
            except (asyncio.CancelledError, Exception):
                pass
            await self._repo.release(thread_id, lease_owner=lease_owner)

    async def _heartbeat(self, thread_id: str, lease_owner: str) -> None:
        interval = max(5.0, self._config.lease_ttl_seconds / 3.0)
        while True:
            await asyncio.sleep(interval)
            if not await self._repo.renew(
                thread_id, lease_owner=lease_owner,
                ttl=self._config.lease_ttl_seconds, now=self._clock(),
            ):
                return

    async def _drive(
        self, record: ThreadRecord, lease_owner: str, ctx: Any
    ) -> Dict[str, Any]:
        thread_id = record.id
        owner = record.owner_key_id
        now = self._clock()

        await self._repo.update(
            thread_id, owner_key_id=owner,
            state=ThreadState.PLANNING, stage="plan",
            started_at=record.started_at or now,
            error_code=None, error_message=None,
        )
        record = await self._require(thread_id, owner)
        plan = self._load_plan(record)
        if plan is None:
            plan = self._planner.plan(
                ResearchRequest.from_dict(record.request))
            record = await self._repo.update(
                thread_id, owner_key_id=owner, plan=plan.to_dict()) or record

        await self._materialise_plan_nodes(record, plan)
        # A crash can leave a node marked running; it was not committed done, so
        # it is retried rather than trusted.
        await self._reset_running_nodes(thread_id, owner)

        control = await self._boundary(record, ctx)
        if control == "stop":
            return await self._finish(record, plan, stopped=True)

        await self._repo.update(
            thread_id, owner_key_id=owner,
            state=ThreadState.EXECUTING, stage="search")
        # Steering can add a query or a source while a round is running, so the
        # search/fetch cycle repeats until nothing pending is left. The round
        # cap keeps a misbehaving client from keeping a thread alive forever.
        for round_index in range(3):
            await self._execute_queries(record, ctx)
            control = await self._boundary(record, ctx)
            if control == "stop":
                return await self._finish(record, plan, stopped=True)

            await self._plan_fetches(record)
            await self._execute_fetches(record, ctx)
            control = await self._boundary(record, ctx)
            if control == "stop":
                return await self._finish(record, plan, stopped=True)

            pending = await self._repo.list_nodes(
                thread_id, owner_key_id=owner,
                kind=NodeKind.QUERY, status=NodeStatus.PENDING)
            if not pending or round_index == 2:
                break
            await self._repo.update(
                thread_id, owner_key_id=owner, stage="search")

        await self._repo.update(
            thread_id, owner_key_id=owner,
            state=ThreadState.VALIDATING, stage="validate")
        control = await self._boundary(record, ctx)
        if control == "stop":
            return await self._finish(record, plan, stopped=True)

        await self._repo.update(
            thread_id, owner_key_id=owner,
            state=ThreadState.SYNTHESIZING, stage="synthesize")
        return await self._finish(record, plan, stopped=False)

    async def _finish(
        self, record: ThreadRecord, plan: ResearchPlan, *, stopped: bool
    ) -> Dict[str, Any]:
        thread_id = record.id
        owner = record.owner_key_id
        # Steering notes are written after the run started; read the row again
        # so the answer reflects every instruction, not the snapshot from the
        # top of the stage machine.
        record = await self._require(thread_id, owner)
        findings = await self._collect_findings(record, plan)
        answer = self._synthesise(record, plan, findings, stopped=stopped)
        tokens = int(answer.pop("_tokens", 0))
        await self._repo.update(
            thread_id, owner_key_id=owner,
            state=ThreadState.COMPLETED,
            stage="stopped" if stopped else "complete",
            result=answer, tokens_used=record.tokens_used + tokens,
            completed_at=self._clock(), resume_on_start=False,
            pause_requested=False, stop_requested=False, cancel_requested=False,
        )
        log.info("thread completed", extra={
            "thread_id": thread_id,
            "status": answer.get("result_status"),
            "sources": answer.get("sources"),
            "tokens": tokens,
        })
        return await self._snapshot(thread_id, owner)

    async def _snapshot(
        self, thread_id: str, owner_key_id: Optional[str]
    ) -> Dict[str, Any]:
        record = await self._require(thread_id, owner_key_id)
        nodes = await self._repo.list_nodes(
            thread_id, owner_key_id=owner_key_id)
        payload = record.to_result(nodes)
        # Flatten the answer into the top level. Every caller -- CLI, REST,
        # MCP task result -- then reads ``answer`` rather than remembering
        # whether it is nested one level deeper for this task type.
        result = payload.pop("result", None)
        if isinstance(result, dict):
            payload.update(result)
        return payload

    # --------------------------------------------------------------- planning

    def _load_plan(self, record: ThreadRecord) -> Optional[ResearchPlan]:
        if not record.plan:
            return None
        try:
            return ResearchPlan.from_dict(record.plan)
        except Exception:
            return None

    async def _materialise_plan_nodes(
        self, record: ThreadRecord, plan: ResearchPlan
    ) -> None:
        existing = await self._repo.list_nodes(
            record.id, owner_key_id=record.owner_key_id,
            kind=NodeKind.QUERY)
        seen = {node.payload.get("query_id") for node in existing}
        ordinal = len(existing)
        for query in plan.queries:
            if query.id in seen:
                continue
            if ordinal >= self._config.max_nodes:
                break
            node = ThreadNode(
                id=new_node_id(), thread_id=record.id,
                kind=NodeKind.QUERY, ordinal=ordinal,
                status=NodeStatus.PENDING, text=query.text,
                payload={
                    "query_id": query.id,
                    "subquestion_id": query.subquestion_id,
                    "priority": query.priority,
                    "source_category": query.source_category,
                },
                created_at=self._clock(), updated_at=self._clock(),
            )
            await self._repo.add_node(node, owner_key_id=record.owner_key_id)
            ordinal += 1

    async def _reset_running_nodes(
        self, thread_id: str, owner_key_id: Optional[str]
    ) -> None:
        for node in await self._repo.list_nodes(
                thread_id, owner_key_id=owner_key_id,
                status=NodeStatus.RUNNING):
            await self._repo.update_node(
                node.id, owner_key_id=owner_key_id,
                status=NodeStatus.PENDING)

    # -------------------------------------------------------------- executing

    async def _execute_queries(self, record: ThreadRecord, ctx: Any) -> None:
        if self._search is None:
            raise ThreadValidationError(
                "no search adapter is configured for threads")
        semaphore = asyncio.Semaphore(self._config.max_concurrent_queries)

        async def one(node: ThreadNode) -> None:
            async with semaphore:
                if await self._boundary(record, ctx) == "stop":
                    return
                await self._repo.update_node(
                    node.id, owner_key_id=record.owner_key_id,
                    status=NodeStatus.RUNNING,
                    attempts=node.attempts + 1)
                try:
                    results = await asyncio.wait_for(
                        self._search(node.text, record.owner_key_id),
                        timeout=self._config.stage_timeout_seconds)
                    cleaned = self._clean_results(results)
                    await self._repo.update_node(
                        node.id, owner_key_id=record.owner_key_id,
                        status=NodeStatus.DONE,
                        result={"count": len(cleaned), "results": cleaned})
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    await self._repo.update_node(
                        node.id, owner_key_id=record.owner_key_id,
                        status=NodeStatus.FAILED,
                        error=_safe_error(exc)[:500])

        # One batch per pass: a steer applied at a node boundary can add a
        # query, and it must run before the round is considered finished.
        for _ in range(self._config.max_nodes):
            nodes = [
                node for node in await self._repo.list_nodes(
                    record.id, owner_key_id=record.owner_key_id,
                    kind=NodeKind.QUERY)
                if node.status in (NodeStatus.PENDING, NodeStatus.RUNNING)
            ]
            if not nodes:
                return
            await self._settle(one(node) for node in nodes)

    async def _settle(self, coros: Any) -> None:
        """Wait for a batch and surface only control-flow exceptions.

        ``return_exceptions=True`` is deliberate: when one worker sees a pause,
        its siblings are already mid-request. Cancelling them would leave nodes
        marked running; waiting lets each one record its own outcome, and the
        thread still stops at the same boundary.
        """
        results = await asyncio.gather(*coros, return_exceptions=True)
        for result in results:
            if isinstance(result, (ThreadPaused, ThreadCancelled)):
                raise result
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, Exception):
                log.warning("thread subtask failed", extra={
                    "error": _safe_error(result)})

    def _clean_results(self, raw: Any) -> List[Dict[str, Any]]:
        cleaned: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for item in raw or ():
            data = _as_dict(item)
            url = str(data.get("link") or data.get("url") or "").strip()
            if not url or url in seen:
                continue
            if not url.lower().startswith(("http://", "https://")):
                continue
            seen.add(url)
            cleaned.append({
                "title": _collapse(str(data.get("title") or ""), 300),
                "url": url,
                "snippet": _collapse(str(data.get("snippet") or ""), 500),
                "engine": str(data.get("engine") or data.get("source") or ""),
                "position": data.get("position"),
            })
            if len(cleaned) >= self._config.max_results_per_query:
                break
        return cleaned

    async def _plan_fetches(self, record: ThreadRecord) -> None:
        existing = await self._repo.list_nodes(
            record.id, owner_key_id=record.owner_key_id, kind=NodeKind.FETCH)
        seen = {node.text for node in existing}
        if len(existing) >= self._config.max_sources:
            return
        queries = await self._repo.list_nodes(
            record.id, owner_key_id=record.owner_key_id, kind=NodeKind.QUERY)
        ordinal = len(existing)
        added = 0
        for query in queries:
            if query.status != NodeStatus.DONE or not query.result:
                continue
            for item in query.result.get("results") or ():
                url = str(item.get("url") or "")
                if not url or url in seen:
                    continue
                if len(existing) + added >= self._config.max_sources:
                    return
                node = ThreadNode(
                    id=new_node_id(), thread_id=record.id,
                    kind=NodeKind.FETCH, ordinal=ordinal,
                    status=NodeStatus.PENDING, text=url,
                    payload={
                        "title": item.get("title") or "",
                        "snippet": item.get("snippet") or "",
                        "query_id": query.payload.get("query_id"),
                        "subquestion_id": query.payload.get("subquestion_id"),
                        "engine": item.get("engine") or "",
                    },
                    created_at=self._clock(), updated_at=self._clock(),
                )
                await self._repo.add_node(
                    node, owner_key_id=record.owner_key_id)
                seen.add(url)
                ordinal += 1
                added += 1

    async def _execute_fetches(self, record: ThreadRecord, ctx: Any) -> None:
        if self._fetch is None:
            return
        semaphore = asyncio.Semaphore(self._config.max_concurrent_fetches)

        async def one(node: ThreadNode) -> None:
            async with semaphore:
                if await self._boundary(record, ctx) == "stop":
                    return
                await self._repo.update_node(
                    node.id, owner_key_id=record.owner_key_id,
                    status=NodeStatus.RUNNING,
                    attempts=node.attempts + 1)
                try:
                    raw = await asyncio.wait_for(
                        self._fetch(node.text),
                        timeout=self._config.stage_timeout_seconds)
                    data = _as_dict(raw)
                    status = str(data.get("status") or "extracted")
                    if status != "extracted":
                        await self._repo.update_node(
                            node.id, owner_key_id=record.owner_key_id,
                            status=NodeStatus.FAILED,
                            error=str(data.get("error") or status)[:500],
                            result={
                                "url": node.text,
                                "status": status,
                                "title": data.get("title") or "",
                            })
                        return
                    await self._repo.update_node(
                        node.id, owner_key_id=record.owner_key_id,
                        status=NodeStatus.DONE,
                        result={
                            "url": data.get("final_url") or node.text,
                            "status": "extracted",
                            "title": _collapse(
                                str(data.get("title") or node.payload.get(
                                    "title") or ""), 300),
                            "domain": data.get("domain") or "",
                            "text": str(data.get("text") or ""),
                            "char_count": int(
                                data.get("char_count") or len(
                                    str(data.get("text") or ""))),
                            "content_hash": data.get("content_hash") or "",
                        })
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    await self._repo.update_node(
                        node.id, owner_key_id=record.owner_key_id,
                        status=NodeStatus.FAILED,
                        error=_safe_error(exc)[:500])

        # A steer can add a source URL directly; keep fetching until no fetch
        # node is left pending, bounded by the node cap.
        for _ in range(self._config.max_nodes):
            nodes = [
                node for node in await self._repo.list_nodes(
                    record.id, owner_key_id=record.owner_key_id,
                    kind=NodeKind.FETCH)
                if node.status in (NodeStatus.PENDING, NodeStatus.RUNNING)
            ]
            if not nodes:
                return
            await self._settle(one(node) for node in nodes)

    # --------------------------------------------------------------- steering

    async def _boundary(
        self, record: ThreadRecord, ctx: Any
    ) -> Optional[str]:
        """Check for stop/pause/cancel and apply pending steering.

        Called before every subtask. The lock makes concurrent workers agree on
        which instruction is applied once, rather than each applying it.
        """
        async with self._steering_lock:
            fresh = await self._require(record.id, record.owner_key_id)
            if fresh.cancel_requested:
                raise ThreadCancelled("thread was cancelled")
            if fresh.pause_requested:
                raise ThreadPaused("thread was paused")
            if fresh.stop_requested:
                return "stop"
            if ctx is not None:
                try:
                    if await ctx.cancel_requested():
                        raise ThreadCancelled("task was cancelled")
                except ThreadCancelled:
                    raise
                except Exception:
                    pass
            return await self._apply_steering(fresh)

    async def _apply_steering(self, record: ThreadRecord) -> Optional[str]:
        pending = await self._repo.pending_steering(
            record.id, owner_key_id=record.owner_key_id)
        if not pending:
            return None
        control: Optional[str] = None
        applied_ids: List[str] = []
        notes: List[str] = []
        for item in pending:
            intent = SteeringIntent(item.action, item.value or item.instruction)
            if item.action == SteeringAction.AUTO:
                intent = parse_action(None, item.instruction)
            if intent.action == SteeringAction.CANCEL:
                await self._repo.mark_steering_applied(
                    [item.id], now=self._clock())
                raise ThreadCancelled("cancelled by instruction")
            if intent.action == SteeringAction.PAUSE:
                await self._repo.mark_steering_applied(
                    [item.id], now=self._clock())
                raise ThreadPaused("paused by instruction")
            if intent.action == SteeringAction.STOP:
                await self._repo.update(
                    record.id, owner_key_id=record.owner_key_id,
                    stop_requested=True)
                await self._repo.skip_unfinished_nodes(
                    record.id, owner_key_id=record.owner_key_id)
                control = "stop"
                applied_ids.append(item.id)
                continue
            if intent.action == SteeringAction.ADD_SOURCE:
                await self._add_source_node(record, intent.value)
            elif intent.action == SteeringAction.ADD_QUERY:
                await self._add_query_node(record, intent.value)
            elif intent.action == SteeringAction.NARROW:
                await self._narrow_pending_queries(record, intent.value)
                notes.append(f"narrowed to {intent.value}")
            elif intent.action == SteeringAction.NOTE:
                notes.append(intent.value)
            applied_ids.append(item.id)
        if notes:
            await self._append_notes(record, notes)
        await self._repo.mark_steering_applied(
            applied_ids, now=self._clock())
        return control

    async def _add_source_node(self, record: ThreadRecord, url: str) -> None:
        nodes = await self._repo.list_nodes(
            record.id, owner_key_id=record.owner_key_id)
        if any(node.kind == NodeKind.FETCH and node.text == url for node in nodes):
            return
        if len(nodes) >= self._config.max_nodes:
            return
        await self._repo.add_node(ThreadNode(
            id=new_node_id(), thread_id=record.id, kind=NodeKind.FETCH,
            ordinal=len(nodes), status=NodeStatus.PENDING, text=url,
            payload={"title": "", "snippet": "", "added_by": "steering"},
            created_at=self._clock(), updated_at=self._clock(),
        ), owner_key_id=record.owner_key_id)

    async def _add_query_node(self, record: ThreadRecord, text: str) -> None:
        nodes = await self._repo.list_nodes(
            record.id, owner_key_id=record.owner_key_id)
        if any(node.kind == NodeKind.QUERY and node.text == text for node in nodes):
            return
        if len(nodes) >= self._config.max_nodes:
            return
        await self._repo.add_node(ThreadNode(
            id=new_node_id(), thread_id=record.id, kind=NodeKind.QUERY,
            ordinal=len(nodes), status=NodeStatus.PENDING, text=text,
            payload={"subquestion_id": "", "added_by": "steering"},
            created_at=self._clock(), updated_at=self._clock(),
        ), owner_key_id=record.owner_key_id)

    async def _narrow_pending_queries(
        self, record: ThreadRecord, qualifier: str
    ) -> None:
        for node in await self._repo.list_nodes(
                record.id, owner_key_id=record.owner_key_id,
                kind=NodeKind.QUERY, status=NodeStatus.PENDING):
            if qualifier.lower() in node.text.lower():
                continue
            await self._repo.update_node(
                node.id, owner_key_id=record.owner_key_id,
                text=f"{node.text} {qualifier}",
                payload={**node.payload, "narrowed_by": qualifier},
            )

    async def _append_notes(
        self, record: ThreadRecord, notes: Sequence[str]
    ) -> None:
        plan = dict(record.plan or {})
        existing = list(plan.get("steering_notes") or [])
        for note in notes:
            if note not in existing:
                existing.append(note[:500])
        plan["steering_notes"] = existing[-_MAX_STEERING_NOTES:]
        await self._repo.update(
            record.id, owner_key_id=record.owner_key_id, plan=plan)

    # -------------------------------------------------------------- synthesis

    async def _collect_findings(
        self, record: ThreadRecord, plan: ResearchPlan
    ) -> Dict[str, Any]:
        nodes = await self._repo.list_nodes(
            record.id, owner_key_id=record.owner_key_id)
        queries = [n for n in nodes if n.kind == NodeKind.QUERY]
        fetches = [n for n in nodes if n.kind == NodeKind.FETCH]

        sources: List[Dict[str, Any]] = []
        for node in fetches:
            if node.status != NodeStatus.DONE or not node.result:
                continue
            text = str(node.result.get("text") or "")
            if not text.strip():
                continue
            sources.append({
                "url": node.result.get("url") or node.text,
                "title": node.result.get("title") or node.payload.get(
                    "title") or "",
                "domain": node.result.get("domain") or "",
                "text": text,
                "subquestion_id": node.payload.get("subquestion_id") or "",
                "added_by": node.payload.get("added_by") or "",
            })
        sources = sources[:_MAX_CITATIONS]

        covered: set[str] = set()
        for source in sources:
            if source["subquestion_id"]:
                covered.add(source["subquestion_id"])
        required = [s for s in plan.subquestions if s.required]
        covered_required = [s for s in required if s.id in covered]

        if not sources:
            status = "blocked"
        elif len(covered_required) >= len(required):
            status = "complete"
        else:
            status = "partial"

        return {
            "sources": sources,
            "queries": [q for q in queries if q.status == NodeStatus.DONE],
            "required": required,
            "covered_required": covered_required,
            "result_status": status,
        }

    def _synthesise(
        self, record: ThreadRecord, plan: ResearchPlan,
        findings: Dict[str, Any], *, stopped: bool,
    ) -> Dict[str, Any]:
        sources: List[Dict[str, Any]] = findings["sources"]
        status = "partial" if stopped and sources else findings["result_status"]
        if stopped and not sources:
            status = "blocked"

        citations = [
            {
                "index": index + 1,
                "url": source["url"],
                "title": source["title"],
                "domain": source["domain"],
            }
            for index, source in enumerate(sources)
        ]
        by_subquestion: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {}
        for index, source in enumerate(sources):
            by_subquestion.setdefault(source["subquestion_id"], []).append(
                (index + 1, source))

        lines: List[str] = [f"# {record.question}", ""]
        summary = (
            f"{len(sources)} source(s) across "
            f"{len(findings['queries'])} completed queries."
        )
        lines.append(summary)
        lines.append("")
        if stopped:
            lines.append(
                "> Stopped on request. This answer covers the work completed "
                "so far, not the whole plan.")
            lines.append("")
        if status == "blocked":
            lines.append(
                "> No source could be read. The result is an honest absence "
                "of evidence, not a negative finding.")
            lines.append("")

        lines.append("## Findings")
        lines.append("")
        for subquestion in plan.subquestions:
            entries = by_subquestion.get(subquestion.id, [])
            if not entries:
                if subquestion.required and status != "blocked":
                    lines.append(f"### {subquestion.text}")
                    lines.append("")
                    lines.append("_No corroborating source was retrieved._")
                    lines.append("")
                continue
            lines.append(f"### {subquestion.text}")
            lines.append("")
            for index, source in entries[:3]:
                excerpt = _collapse(source["text"], _EXCERPT_CHARS)
                if not excerpt:
                    excerpt = _collapse(
                        source.get("title") or source["url"], 300)
                lines.append(f"- {excerpt} ([{index}]({source['url']}))")
            lines.append("")

        if sources:
            lines.append("## Sources")
            lines.append("")
            for citation in citations:
                title = citation["title"] or citation["domain"] or citation["url"]
                lines.append(
                    f"{citation['index']}. [{title}]({citation['url']})")
            lines.append("")

        lines.append("## Method")
        lines.append("")
        issued = [q.text for q in findings["queries"]]
        if issued:
            lines.append("Queries issued: " + "; ".join(
                f"`{text}`" for text in issued[:12]))
        else:
            lines.append("No query completed before the thread stopped.")
        notes = list((record.plan or {}).get("steering_notes") or [])
        if notes:
            lines.append("")
            lines.append("Steering applied: " + "; ".join(notes[-10:]))
        lines.append("")
        lines.append(
            f"Coverage: {len(findings['covered_required'])}/"
            f"{len(findings['required'])} required subquestions corroborated.")

        answer = "\n".join(lines).strip() + "\n"
        tokens = max(1, len(answer) // 4)
        if tokens > record.token_budget:
            allowed = max(1_000, record.token_budget * 4)
            answer = answer[:allowed].rstrip() + (
                "\n\n> Truncated at the thread's token budget.\n")
            tokens = record.token_budget

        return {
            "answer": answer,
            "format": "markdown",
            "result_status": status,
            "citations": citations,
            "sources": len(sources),
            "queries": len(findings["queries"]),
            "coverage": {
                "required": len(findings["required"]),
                "covered": len(findings["covered_required"]),
            },
            "steering": list((record.plan or {}).get("steering_notes") or []),
            "stopped": stopped,
            "tokens_estimated": tokens,
            "_tokens": tokens,
        }

    # ---------------------------------------------------------------- helpers

    async def _require(
        self, thread_id: str, owner_key_id: Optional[str]
    ) -> ThreadRecord:
        record = await self._repo.get(thread_id, owner_key_id=owner_key_id)
        if record is None:
            raise ThreadNotFound(
                f"no such thread: {thread_id}",
                details={"thread_id": thread_id})
        return record


__all__ = ["SearchFn", "FetchFn", "ThreadManager"]
