"""``jiro trust`` - inspect, rank and override source reputation."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any, Optional

import typer
from rich.console import Console
from rich.table import Table

if TYPE_CHECKING:
    from jiro.trust.graph import TrustEngine

trust_app = typer.Typer(
    help=(
        "Source reputation: ranked report, one domain's evidence, or a "
        "manual override."
    ),
    no_args_is_help=False,
    invoke_without_command=True,
)
console = Console()


async def _with_trust(action):
    from jiro.config import Settings
    from jiro.db import Database
    from jiro.memory.app import build_memory_service
    from jiro.trust.graph import TrustEngine

    settings = Settings.load()
    db = Database(settings.db_path)
    await db.connect()
    stack = None
    try:
        stack = await build_memory_service(settings, db)
        memory_db = (stack.database if stack is not None else None) or db
        engine = TrustEngine(
            memory_db, store=(stack.trust if stack is not None else None))
        return await action(engine)
    finally:
        if stack is not None:
            await stack.close()
        await db.close()


def _emit(payload: Any, as_json: bool) -> None:
    if as_json:
        console.print_json(json.dumps(payload, default=str))
    else:
        console.print_json(json.dumps(payload, indent=2, default=str))


def _render_report(report: Any) -> None:
    if not report.entries:
        console.print(
            f"[yellow]No trust observations in the last "
            f"{report.window_days} days.[/yellow]"
        )
        return
    table = Table(
        title=(
            "Top reliable sources"
            + (f" (last {report.window_days} days)"
               if report.window_days else " (all time)")
        )
    )
    table.add_column("#", justify="right")
    table.add_column("Domain", style="cyan")
    table.add_column("Score", justify="right")
    table.add_column("95% CI", justify="right")
    table.add_column("n", justify="right")
    table.add_column("Verified", justify="right")
    table.add_column("Source")
    for entry in report.entries:
        table.add_row(
            str(entry.rank),
            entry.domain,
            f"{entry.score:.3f}",
            entry.interval,
            str(entry.interactions),
            str(entry.verified),
            "override" if entry.overridden else "observed",
        )
    console.print(table)
    prior = report.prior
    console.print(
        f"[dim]{report.total_domains} domains tracked · "
        f"prior Beta({prior['alpha']:.1f}, {prior['beta']:.1f}) · "
        "CI is the 95% normal approximation to the Beta posterior[/dim]"
    )


def _render_domain(node: Any) -> None:
    trust = node.get("trust") or {}
    console.print(
        f"[bold]{node.get('domain')}[/bold] score "
        f"[green]{trust.get('score', 0):.3f}[/green]"
        + (" [yellow](override)[/yellow]" if trust.get("overridden") else "")
    )
    components = trust.get("components") or {}
    if components:
        table = Table(title="Signals")
        table.add_column("Signal")
        table.add_column("Value", justify="right")
        for name, value in components.items():
            table.add_row(name, f"{value:.3f}")
        console.print(table)
    edges = node.get("edges") or []
    if edges:
        table = Table(title="Graph edges")
        table.add_column("Other domain", style="cyan")
        table.add_column("Kind")
        table.add_column("Seen", justify="right")
        table.add_column("Last seen")
        for edge in edges:
            other = (
                edge["target"] if edge["source"] == node.get("domain")
                else edge["source"]
            )
            table.add_row(
                other, edge["kind"], str(edge["observations"]),
                str(edge.get("last_seen") or ""),
            )
        console.print(table)
    else:
        console.print("[dim]No corroboration edges recorded yet.[/dim]")


@trust_app.callback()
def main(
    ctx: typer.Context,
    domain: Optional[str] = typer.Argument(
        None, help="Show one domain instead of the ranked report."),
    report: bool = typer.Option(
        False, "--report", help="Ranked report with confidence intervals."),
    set_domain: Optional[str] = typer.Option(
        None, "--set", metavar="DOMAIN",
        help="Persist a manual score for DOMAIN."),
    clear_domain: Optional[str] = typer.Option(
        None, "--clear", metavar="DOMAIN",
        help="Remove a manual score and read the posterior again."),
    score: Optional[float] = typer.Option(
        None, "--score", min=0.0, max=1.0,
        help="Score to use with --set (0.0-1.0)."),
    reason: str = typer.Option(
        "", "--reason", help="Why the override exists (audit trail)."),
    days: int = typer.Option(30, "--days", min=0, max=3650,
                             help="Report window; 0 means all time."),
    limit: int = typer.Option(10, "--limit", min=1, max=100),
    min_interactions: int = typer.Option(1, "--min-interactions", min=1),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON output."),
) -> None:
    """Show reputation, or write an override with --set."""
    if ctx.invoked_subcommand is not None:
        return

    if set_domain is not None:
        if score is None:
            console.print("[red]--set needs --score[/red]")
            raise typer.Exit(2)
        async def override_action(engine: TrustEngine) -> Any:
            updated = await engine.override(
                set_domain, score, reason=reason)
            return updated.to_dict()

        payload = asyncio.run(_with_trust(override_action))
        if as_json:
            _emit(payload, True)
        else:
            console.print(
                f"Set [cyan]{payload['domain']}[/cyan] to "
                f"[green]{payload['score']:.3f}[/green]"
                + (f" · {reason}" if reason else "")
            )
            console.print(
                "[dim]The override wins over the posterior and is used by "
                "web_query trust filters.[/dim]")
        return

    if clear_domain is not None:
        async def clear_action(engine: TrustEngine) -> Any:
            removed = await engine.clear_override(clear_domain)
            restored = await engine.get(clear_domain)
            return {
                "removed": removed,
                "domain": restored.domain,
                "score": round(restored.score, 4),
            }

        payload = asyncio.run(_with_trust(clear_action))
        if as_json:
            _emit(payload, True)
        else:
            state = "cleared" if payload["removed"] else "had no override"
            console.print(
                f"[cyan]{payload['domain']}[/cyan] {state}; "
                f"posterior score is [green]{payload['score']:.3f}[/green]")
        return

    if domain:
        async def node_action(engine: TrustEngine) -> Any:
            return await engine.graph.node(
                domain, store=engine.store)

        payload = asyncio.run(_with_trust(node_action))
        if as_json:
            _emit(payload, True)
        else:
            _render_domain(payload)
        return

    async def report_action(engine: TrustEngine) -> Any:
        return await engine.report(
            limit=limit, days=days, min_interactions=min_interactions)

    result = asyncio.run(_with_trust(report_action))
    if as_json:
        _emit(result.to_dict(), True)
    else:
        _render_report(result)


__all__ = ["trust_app"]
