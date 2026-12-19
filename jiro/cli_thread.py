"""``jiro thread`` CLI commands.

The CLI is a first-class client of the same durable store the server uses. It
opens the database, builds a manager, performs one operation, and closes.

``jiro thread "Research X"`` runs the thread in this process so it works without
a server. ``--detach`` only persists it; a running ``jiro serve`` sweeps queued
threads and picks it up.

Set ``JIRO_THREAD_OWNER`` to operate on an authenticated key's namespace. With
no owner, commands use the anonymous/system namespace.
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any, Dict, Optional

import typer
from rich.console import Console
from rich.table import Table
from typer.core import TyperGroup


class DefaultThreadGroup(TyperGroup):
    """Treat an unknown first token as a question for ``spawn``.

    This is what makes both ``jiro thread "Research X"`` and
    ``jiro thread status <id>`` work without a second top-level command.
    """

    def resolve_command(self, ctx: Any, args: Any) -> Any:
        try:
            return super().resolve_command(ctx, args)
        except Exception:
            return "spawn", self.commands["spawn"], args


thread_app = typer.Typer(
    cls=DefaultThreadGroup,
    help="Spawn, steer, pause and collect persistent research threads.",
    no_args_is_help=True,
    invoke_without_command=True,
)
console = Console()


def _owner() -> Optional[str]:
    value = os.environ.get("JIRO_THREAD_OWNER", "").strip()
    return value or None


async def _with_threads(action, *, with_adapters: bool = False):
    from jiro.config import Settings
    from jiro.db import Database
    from jiro.threads.app import build_thread_manager, prepare_thread_manager

    settings = Settings.load()
    db = Database(settings.db_path)
    await db.connect()
    client = None
    try:
        orchestrator = None
        if with_adapters:
            # Only spawn/resume need the search engine stack; status/steer/kill
            # read the thread store directly and shouldn't pay ~1s to import it.
            from jiro.cache import CacheManager
            from jiro.scraping.client import ScrapingClient
            from jiro.scraping.engines import SearchOrchestrator

            client = ScrapingClient(settings)
            cache = CacheManager(
                db if settings.cache_type == "sqlite" else None,
                memory=settings.cache_type == "memory",
                ttl=settings.cache_ttl,
            )
            orchestrator = SearchOrchestrator(settings, client, cache)
        manager = build_thread_manager(
            settings, db, orchestrator=orchestrator, client=client)
        if manager is None:
            console.print("[red]threads are disabled or failed to initialise[/red]")
            raise typer.Exit(1)
        try:
            await prepare_thread_manager(manager)
        except Exception:
            console.print("[red]thread schema is incomplete[/red]")
            raise typer.Exit(1)
        try:
            return await action(manager)
        except Exception as exc:
            from jiro.threads.errors import ThreadError
            if isinstance(exc, ThreadError):
                from jiro.cli_ui import console as _c, error
                _c.print(error(str(exc)))
                raise typer.Exit(1)
            raise
    finally:
        if client is not None:
            await client.close()
        await db.close()


def _emit(payload: Any, as_json: bool) -> None:
    if as_json:
        console.print_json(json.dumps(payload, default=str))
        return
    console.print_json(json.dumps(payload, indent=2, default=str))


def _show(payload: Dict[str, Any], as_json: bool) -> None:
    """Render a thread result: answer when present, status otherwise."""
    if as_json:
        console.print_json(json.dumps(payload, default=str))
        return
    from rich.markdown import Markdown
    from rich.panel import Panel

    result = payload.get("result") or {}
    if not isinstance(result, dict):
        result = {}
    answer = payload.get("answer") or result.get("answer")
    result_status = payload.get("result_status") or result.get("result_status")
    if answer:
        console.print(Panel(
            Markdown(answer),
            title=f"thread {payload.get('thread_id')} ({result_status})",
            border_style="green" if result_status == "complete"
            else "yellow",
        ))
        return
    progress = payload.get("progress") or {}
    console.print(
        f"[bold]{payload.get('thread_id')}[/bold] "
        f"{payload.get('state')} / {payload.get('stage')} "
        f"({progress.get('nodes_done', 0)}/{progress.get('nodes_total', 0)} nodes)")
    if payload.get("error"):
        console.print(f"[red]{payload['error']}[/red]")
    if not answer:
        console.print_json(json.dumps(payload, indent=2, default=str))


def _spawn(
    question: str, *, detach: bool, as_json: bool, token_budget: Optional[int],
) -> None:
    async def action(manager):
        record = await manager.create(
            question, owner_key_id=_owner(), token_budget=token_budget,
            start=detach)
        if detach:
            return await manager.status(record.id, owner_key_id=_owner())
        return await manager.run(record.id, owner_key_id=_owner())

    payload = asyncio.run(_with_threads(action, with_adapters=not detach))
    _show(payload, as_json)


@thread_app.command("spawn")
def spawn(
    question: str = typer.Argument(..., help="The research question"),
    detach: bool = typer.Option(
        False, "--detach", help="Persist and return immediately; a running "
                               "server picks it up"),
    token_budget: Optional[int] = typer.Option(
        None, min=1000, max=1_000_000, help="Answer token ceiling"),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON output"),
) -> None:
    """Spawn a thread and wait for its answer (default)."""
    _spawn(question, detach=detach, as_json=as_json,
           token_budget=token_budget)


@thread_app.command("status")
def status(
    thread_id: str = typer.Argument(..., help="Thread id"),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON output"),
) -> None:
    """Show stage, progress and pending instructions."""
    payload = asyncio.run(_with_threads(
        lambda manager: manager.status(thread_id, owner_key_id=_owner())))
    _emit(payload, as_json)


@thread_app.command("steer")
def steer(
    thread_id: str = typer.Argument(..., help="Thread id"),
    instruction: str = typer.Argument(..., help="Mid-flight instruction"),
    action: Optional[str] = typer.Option(
        None, help="add_source|add_query|narrow|stop|pause|cancel|note"),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON output"),
) -> None:
    """Add a source, narrow the scope, or stop early."""
    payload = asyncio.run(_with_threads(lambda manager: manager.steer(
        thread_id, instruction, owner_key_id=_owner(), action=action)))
    _emit(payload, as_json)


@thread_app.command("kill")
def kill(
    thread_id: str = typer.Argument(..., help="Thread id"),
    hard: bool = typer.Option(
        False, "--hard", help="Cancel permanently instead of pausing"),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON output"),
) -> None:
    """Stop a thread at the next boundary.

    The default is a pause: the plan and completed nodes survive, and a server
    restart (or ``jiro thread resume``) continues from where it stopped.
    ``--hard`` is terminal.
    """

    async def action(manager):
        if hard:
            await manager.cancel(thread_id, owner_key_id=_owner())
        else:
            # ``jiro thread kill`` is the "kill it and bring the server back"
            # path in the acceptance criteria, so the pause opts into the
            # startup resume. A pause issued from the REST API or MCP does not.
            await manager.pause(
                thread_id, owner_key_id=_owner(), resume_on_start=True)
        return await manager.status(thread_id, owner_key_id=_owner())

    payload = asyncio.run(_with_threads(action))
    if not as_json:
        note = ("cancelled permanently" if hard
                else "paused; resume with `jiro thread resume` or restart serve")
        console.print(f"[yellow]{note}[/yellow]")
    _emit(payload, as_json)


@thread_app.command("resume")
def resume(
    thread_id: str = typer.Argument(..., help="Thread id"),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON output"),
) -> None:
    """Resume a paused thread from its last completed node."""

    async def action(manager):
        await manager.resume(thread_id, owner_key_id=_owner())
        if manager.runtime is None:
            return await manager.run(thread_id, owner_key_id=_owner())
        return await manager.status(thread_id, owner_key_id=_owner())

    payload = asyncio.run(_with_threads(action, with_adapters=True))
    _show(payload, as_json)


@thread_app.command("result")
def result(
    thread_id: str = typer.Argument(..., help="Thread id"),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON output"),
) -> None:
    """Print the final answer, or the partial result if still running."""
    payload = asyncio.run(_with_threads(
        lambda manager: manager.result(thread_id, owner_key_id=_owner())))
    _show(payload, as_json)


@thread_app.command("list")
def list_threads(
    state: str = typer.Option("all", help="all|queued|paused|completed|..."),
    limit: int = typer.Option(50, min=1, max=200),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON output"),
) -> None:
    """List threads for this owner, newest first."""

    async def action(manager):
        from jiro.threads.types import ThreadState

        states = []
        if state != "all":
            try:
                states = [ThreadState(state)]
            except ValueError:
                console.print(f"[red]unknown state '{state}'[/red]")
                raise typer.Exit(1)
        return await manager.list(
            owner_key_id=_owner(), states=states, limit=limit)

    records = asyncio.run(_with_threads(action))
    if as_json:
        console.print_json(json.dumps(
            [record.to_status() for record in records], default=str))
        return
    table = Table(title="Research threads")
    table.add_column("id")
    table.add_column("state")
    table.add_column("stage")
    table.add_column("question", overflow="fold")
    table.add_column("updated")
    for record in records:
        table.add_row(
            record.id, record.state.value, record.stage,
            record.question[:80],
            str(record.to_status().get("updated_at") or ""),
        )
    console.print(table)


__all__ = ["thread_app"]
