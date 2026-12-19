"""``jiro heal`` commands."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, List, Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

if TYPE_CHECKING:
    from jiro.heal.types import HealOutcome, HealPatch

console = Console()

heal_app = typer.Typer(
    help="Detect and repair broken scraper selectors.",
    invoke_without_command=True,
    no_args_is_help=False,
)


async def _with_heal(action):
    from jiro.config import Settings
    from jiro.db import Database
    from jiro.heal.app import build_heal_manager, prepare_heal_manager

    settings = Settings.load()
    db = Database(settings.db_path)
    await db.connect()
    try:
        manager = build_heal_manager(settings, db)
        if manager is None:
            console.print("[red]self-healing is disabled or failed to start[/red]")
            raise typer.Exit(1)
        try:
            await prepare_heal_manager(manager)
        except Exception:
            console.print("[red]heal schema is incomplete[/red]")
            raise typer.Exit(1)
        return await action(manager)
    finally:
        await db.close()


def _status_color(status: str) -> str:
    return {
        "applied": "green",
        "healthy": "green",
        "dry_run": "cyan",
        "fallback": "red",
        "skipped": "yellow",
    }.get(status, "white")


def _print_outcomes(outcomes: List[HealOutcome], as_json: bool) -> None:
    if as_json:
        console.print_json(json.dumps(
            [outcome.to_dict() for outcome in outcomes], default=str))
        return
    table = Table(title="Scraper healing")
    table.add_column("scraper")
    table.add_column("status")
    table.add_column("selectors")
    table.add_column("pass")
    table.add_column("detail", overflow="fold")
    for outcome in outcomes:
        selectors = len(outcome.schema.fields) if outcome.schema else 0
        rate = (f"{outcome.report.pass_rate:.0%}"
                if outcome.report else "-")
        table.add_row(
            outcome.scraper,
            f"[{_status_color(outcome.status)}]{outcome.status}"
            f"[/{_status_color(outcome.status)}]",
            str(selectors), rate, outcome.message[:160],
        )
    console.print(table)


def _print_history(patches: List[HealPatch], as_json: bool) -> None:
    if as_json:
        console.print_json(json.dumps(
            [patch.to_dict() for patch in patches], default=str))
        return
    if not patches:
        console.print("[yellow]no heal patches recorded yet[/yellow]")
        return
    table = Table(title="Heal patches")
    table.add_column("when")
    table.add_column("scraper")
    table.add_column("status")
    table.add_column("pass")
    table.add_column("source")
    table.add_column("review")
    table.add_column("error", overflow="fold")
    for patch in patches:
        table.add_row(
            f"{patch.created_at:.0f}", patch.scraper, patch.status.value,
            f"{patch.pass_rate:.0%}", patch.source,
            "yes" if patch.review_required else "no",
            (patch.error or "")[:120],
        )
    console.print(table)
    for patch in patches:
        if not patch.diff:
            continue
        title = (
            f"{patch.scraper} v{patch.before.version} -> "
            f"v{patch.after.version} ({patch.status.value})")
        console.print(Panel(patch.diff, title=title, border_style="cyan"))


@heal_app.callback()
def heal(
    all_scrapers: bool = typer.Option(
        False, "--all", help="Repair every scraper with samples"),
    scraper: Optional[str] = typer.Option(
        None, "--scraper", help="Repair one scraper by name"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Preview a repair without applying it"),
    history: bool = typer.Option(
        False, "--history", help="Show previous repair attempts"),
    limit: int = typer.Option(50, "--limit", min=1, max=500),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON output"),
) -> None:
    """Detect a broken schema, propose selectors and hot-patch the scraper.

    Examples:

        jiro heal --all

        jiro heal --scraper reddit --dry-run

        jiro heal --history
    """
    from jiro.heal.errors import HealError

    if history:
        patches = asyncio.run(_with_heal(
            lambda manager: manager.history(scraper, limit=limit)))
        _print_history(patches, as_json)
        return

    if not all_scrapers and not scraper:
        all_scrapers = True

    async def action(manager):
        if scraper:
            return [await manager.heal(scraper, dry_run=dry_run)]
        return await manager.heal_all(dry_run=dry_run)

    try:
        outcomes = asyncio.run(_with_heal(action))
    except HealError as exc:
        console.print(f"[red]{exc.message}[/red]")
        raise typer.Exit(1)
    _print_outcomes(outcomes, as_json)


async def show_history(
    scraper: Optional[str] = None, *, limit: int = 50,
    as_json: bool = False,
) -> None:
    patches = await _with_heal(
        lambda manager: manager.history(scraper, limit=limit))
    _print_history(patches, as_json)


__all__ = ["heal_app", "show_history"]
