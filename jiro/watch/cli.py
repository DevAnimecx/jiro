"""``jiro watch`` CLI commands.

The CLI is a first-class client of the same durable rule store the server uses.
It opens the database, builds a manager, performs one operation, and closes.
Set ``JIRO_WATCH_OWNER`` to operate on an authenticated key's namespace.
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime
from typing import Any, Optional

import typer
from rich.console import Console
from rich.table import Table

from jiro.watch.errors import WatchError
from jiro.watch.manager import parse_duration
from jiro.watch.types import CheckStatus, WatchKind

watch_app = typer.Typer(
    help="Watch the web for changes and alert on them.",
    no_args_is_help=True,
)
console = Console()


def _owner() -> Optional[str]:
    value = os.environ.get("JIRO_WATCH_OWNER", "").strip()
    return value or None


async def _with_watch(action, *, with_adapters: bool = False):
    from jiro.cache import CacheManager
    from jiro.config import Settings
    from jiro.db import Database
    from jiro.scraping.client import ScrapingClient
    from jiro.scraping.engines import SearchOrchestrator
    from jiro.watch.app import build_watch_manager, prepare_watch_manager

    settings = Settings.load()
    db = Database(settings.db_path)
    await db.connect()
    client = None
    try:
        orchestrator = None
        if with_adapters:
            client = ScrapingClient(settings)
            cache = CacheManager(
                db if settings.cache_type == "sqlite" else None,
                memory=settings.cache_type == "memory",
                ttl=settings.cache_ttl,
            )
            orchestrator = SearchOrchestrator(settings, client, cache)
        manager = build_watch_manager(
            settings, db, orchestrator=orchestrator, client=client)
        if manager is None:
            console.print("[red]watch is disabled or failed to initialise[/red]")
            raise typer.Exit(1)
        try:
            await prepare_watch_manager(manager)
        except Exception:
            console.print("[red]watch schema is incomplete[/red]")
            raise typer.Exit(1)
        return await action(manager)
    finally:
        if client is not None:
            await client.close()
        await db.close()


def _emit(payload: Any, as_json: bool) -> None:
    if as_json:
        console.print_json(json.dumps(payload, default=str))
        return
    console.print_json(json.dumps(payload, indent=2, default=str))


def _interval_text(seconds: float) -> str:
    if seconds % 86_400 == 0:
        return f"{int(seconds // 86_400)}d"
    if seconds % 3_600 == 0:
        return f"{int(seconds // 3_600)}h"
    if seconds % 60 == 0:
        return f"{int(seconds // 60)}m"
    return f"{int(seconds)}s"


def _when(value: Optional[float]) -> str:
    if not value:
        return "-"
    return datetime.fromtimestamp(value).isoformat(timespec="seconds")


@watch_app.command("add")
def add(
    topic: Optional[str] = typer.Option(
        None, "--topic", help="A search query to monitor"),
    url: Optional[str] = typer.Option(
        None, "--url", help="A page to monitor"),
    social: bool = typer.Option(
        False, "--social", help="Monitor a social platform query"),
    platform: str = typer.Option(
        "", "--platform", help="reddit | x | youtube | ..."),
    query: Optional[str] = typer.Option(
        None, "--query", help="The social query (with --social)"),
    interval: str = typer.Option(
        "1h", "--interval", help="60s, 5m, 1h, 7d"),
    diff: bool = typer.Option(
        False, "--diff", help="Report a text diff on change (URL default)"),
    semantic: bool = typer.Option(
        False, "--semantic", help="Also score semantic similarity (opt-in)"),
    condition: str = typer.Option(
        "changed", "--condition",
        help="changed | contains:TEXT | not_contains:TEXT"),
    alert: Optional[str] = typer.Option(
        "mcp", "--alert",
        help="mcp | log | none | webhook:https://..."),
    alert_mcp: bool = typer.Option(
        False, "--alert-mcp", help="Shorthand for --alert mcp"),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON output"),
) -> None:
    """Add a watch rule.

    Examples:

        jiro watch add --topic "OpenAI pricing" --interval 1h

        jiro watch add --url https://competitor.com/pricing --diff

        jiro watch add --social --platform reddit --query "jirosearch"
    """
    chosen = [name for name, value in (
        ("--url", url), ("--topic", topic),
        ("--social", True if social else None),
    ) if value]
    if len(chosen) != 1:
        console.print(
            "[red]choose exactly one of --url, --topic or --social[/red]")
        raise typer.Exit(2)

    if url:
        kind, target = WatchKind.URL, url
    elif social:
        kind = WatchKind.SOCIAL
        target = query or topic or ""
        if not platform:
            console.print("[red]--social needs --platform[/red]")
            raise typer.Exit(2)
    else:
        kind, target = WatchKind.TOPIC, topic or ""

    async def action(manager):
        rule = await manager.create(
            kind, target, owner_key_id=_owner(),
            interval_seconds=parse_duration(interval, field="interval"),
            platform=platform, condition=condition,
            alert="mcp" if alert_mcp else (alert or "mcp"),
            diff_mode="semantic" if semantic else "text",
        )
        return rule.to_dict()

    try:
        payload = asyncio.run(_with_watch(action))
    except WatchError as exc:
        console.print(f"[red]{exc.message}[/red]")
        raise typer.Exit(1)
    _emit(payload, as_json)


@watch_app.command("list")
def list_rules(
    all_rules: bool = typer.Option(
        False, "--all", help="Include paused rules"),
    limit: int = typer.Option(50, min=1, max=200),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON output"),
) -> None:
    """List watch rules for this owner."""
    payload = asyncio.run(_with_watch(lambda manager: manager.list(
        owner_key_id=_owner(), enabled=None if all_rules else True,
        limit=limit)))
    records = [rule.to_dict() for rule in payload]
    if as_json:
        console.print_json(json.dumps(records, default=str))
        return
    table = Table(title="Watch rules")
    table.add_column("id")
    table.add_column("kind")
    table.add_column("target", overflow="fold")
    table.add_column("every")
    table.add_column("alert")
    table.add_column("next")
    for rule in payload:
        table.add_row(
            rule.id, rule.kind.value,
            rule.target + (f" ({rule.platform})" if rule.platform else ""),
            _interval_text(rule.interval_seconds), rule.alert,
            "paused" if not rule.enabled else _when(rule.next_check_at),
        )
    console.print(table)


@watch_app.command("remove")
def remove(
    rule_id: str = typer.Argument(..., help="Watch rule id"),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON output"),
) -> None:
    """Delete a rule and its history."""
    try:
        asyncio.run(_with_watch(
            lambda manager: manager.remove(rule_id, owner_key_id=_owner())))
    except WatchError as exc:
        console.print(f"[red]{exc.message}[/red]")
        raise typer.Exit(1)
    _emit({"removed": rule_id}, as_json)


@watch_app.command("pause")
def pause(
    rule_id: str = typer.Argument(..., help="Watch rule id"),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON output"),
) -> None:
    """Stop checking a rule until it is resumed."""
    try:
        rule = asyncio.run(_with_watch(
            lambda manager: manager.pause(rule_id, owner_key_id=_owner())))
    except WatchError as exc:
        console.print(f"[red]{exc.message}[/red]")
        raise typer.Exit(1)
    _emit(rule.to_dict(), as_json)


@watch_app.command("resume")
def resume(
    rule_id: str = typer.Argument(..., help="Watch rule id"),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON output"),
) -> None:
    """Resume a paused rule; the next check runs immediately."""
    try:
        rule = asyncio.run(_with_watch(
            lambda manager: manager.resume(rule_id, owner_key_id=_owner())))
    except WatchError as exc:
        console.print(f"[red]{exc.message}[/red]")
        raise typer.Exit(1)
    _emit(rule.to_dict(), as_json)


@watch_app.command("check")
def check(
    rule_id: str = typer.Argument(..., help="Watch rule id"),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON output"),
) -> None:
    """Check a rule now instead of waiting for the scheduler."""
    try:
        result = asyncio.run(_with_watch(
            lambda manager: manager.check(
                rule_id, owner_key_id=_owner(), force=True),
            with_adapters=True))
    except WatchError as exc:
        console.print(f"[red]{exc.message}[/red]")
        raise typer.Exit(1)
    if as_json:
        console.print_json(json.dumps(result.to_dict(), default=str))
        return
    color = {
        CheckStatus.CHANGED: "yellow",
        CheckStatus.ERROR: "red",
        CheckStatus.BASELINE: "cyan",
    }.get(result.status, "green")
    console.print(f"[{color}]{result.status.value}[/{color}] {result.summary}")
    if result.diff:
        console.print(result.diff)


@watch_app.command("history")
def history(
    rule_id: str = typer.Argument(..., help="Watch rule id"),
    last: str = typer.Option("30d", "--last", help="7d, 24h, 90m"),
    limit: int = typer.Option(200, min=1, max=1000),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON output"),
) -> None:
    """Show checks and changes for a rule."""
    window = parse_duration(last, field="last")
    try:
        checks = asyncio.run(_with_watch(lambda manager: manager.history(
            rule_id, owner_key_id=_owner(), last_seconds=window,
            limit=limit)))
    except WatchError as exc:
        console.print(f"[red]{exc.message}[/red]")
        raise typer.Exit(1)
    if as_json:
        console.print_json(json.dumps(
            [item.to_dict() for item in checks], default=str))
        return
    table = Table(title=f"Watch history: {rule_id}")
    table.add_column("when")
    table.add_column("status")
    table.add_column("+/-")
    table.add_column("summary", overflow="fold")
    for item in checks:
        table.add_row(
            _when(item.checked_at), item.status.value,
            f"+{item.added_words}/-{item.removed_words}",
            item.summary[:120],
        )
    console.print(table)


@watch_app.command("run")
def run(
    once: bool = typer.Option(
        False, "--once", help="Run due rules once and exit"),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON output"),
) -> None:
    """Run the scheduler in the foreground (for installs without `serve`)."""
    async def action(manager):
        if once:
            results = await manager.run_due()
            return [item.to_dict() for item in results]

        console.print(
            f"[green]watching every {manager.config.tick_seconds:g}s; "
            "Ctrl-C to stop[/green]")
        try:
            while True:
                results = await manager.run_due()
                await manager.prune_history()
                if results:
                    console.print(f"checked {len(results)} rule(s)")
                await asyncio.sleep(manager.config.tick_seconds)
        except (KeyboardInterrupt, asyncio.CancelledError):
            return []

    payload = asyncio.run(_with_watch(action, with_adapters=True))
    _emit(payload, as_json)


__all__ = ["watch_app"]
