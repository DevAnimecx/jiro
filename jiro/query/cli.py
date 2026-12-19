"""``jiro query`` - run a structured query over the web."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import typer
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

query_app = typer.Typer(
    help="Query the web like a database with a restricted SQL dialect.",
    no_args_is_help=True,
)
console = Console()

EXAMPLE = (
    "SELECT facts, sources, confidence FROM web\n"
    "WHERE topic = 'Indian startup funding Q4 2026'\n"
    "  AND freshness < 7d AND trust > 0.8\n"
    "ORDER BY relevance DESC LIMIT 10"
)


async def _with_query(action):
    from jiro.cache import CacheManager
    from jiro.config import Settings
    from jiro.db import Database
    from jiro.query.service import build_web_query_executor
    from jiro.scraping.client import ScrapingClient
    from jiro.scraping.engines import SearchOrchestrator

    settings = Settings.load()
    db = Database(settings.db_path)
    await db.connect()
    client = None
    try:
        client = ScrapingClient(settings)
        cache = CacheManager(
            db if settings.cache_type == "sqlite" else None,
            memory=settings.cache_type == "memory",
            ttl=settings.cache_ttl,
        )
        orchestrator = SearchOrchestrator(settings, client, cache)
        executor = build_web_query_executor(
            settings, db, orchestrator, scraper=client)
        if executor is None:
            return None
        return await action(executor)
    finally:
        if client is not None:
            await client.close()
        await db.close()


def _print_result(result: Any) -> None:
    console.print(Panel.fit(
        f"[bold]{len(result.facts)}[/bold] facts from "
        f"[bold]{len(result.sources)}[/bold] sources\n"
        f"confidence: {result.confidence:.3f} | "
        f"elapsed: {result.diagnostics.get('elapsed_ms', 0)} ms",
        title="Jiro Web Query",
    ))

    if result.facts:
        table = Table("ID", "Confidence", "Domain", "Freshness", "Fact")
        for fact in result.facts:
            freshness = (f"{fact.freshness_days:.1f}d"
                         if fact.freshness_days is not None else "-")
            table.add_row(
                fact.id,
                f"{fact.confidence:.2f}",
                escape(fact.domain or "-"),
                freshness,
                escape(fact.text[:240]),
            )
        console.print(table)

    if result.sources:
        source_table = Table("ID", "URL", "Trust", "Freshness")
        for source in result.sources:
            trust = f"{source.trust:.2f}" if source.trust is not None else "-"
            if source.trust is not None and not source.trust_known:
                trust += " (prior)"
            freshness = (f"{source.freshness_days:.1f}d"
                         if source.freshness_days is not None else "-")
            source_table.add_row(
                source.id, escape(source.url), trust, freshness)
        console.print(source_table)

    excluded = result.diagnostics.get("excluded") or {}
    removed = {key: value for key, value in excluded.items() if value}
    if removed:
        console.print("[dim]filtered: " + ", ".join(
            f"{key}={value}" for key, value in removed.items()) + "[/dim]")
    for gap in result.gaps:
        console.print(f"[yellow]gap[/yellow] {gap}")


@query_app.command("run")
def query_run(
    sql: str = typer.Argument(..., help="SQL-like query. See docs/web_query.md."),
    json_output: bool = typer.Option(False, "--json", "-j"),
) -> None:
    """Execute a structured web query and print cited facts.

    Example:

        jiro query "SELECT facts, sources, confidence FROM web WHERE topic = 'rust 2026' LIMIT 5"
    """
    from jiro.query.errors import WebQueryError

    try:
        result = asyncio.run(_with_query(lambda executor: executor.run(sql)))
    except WebQueryError as exc:
        console.print(f"[red]{exc.code}[/red] {escape(str(exc))}")
        raise typer.Exit(1)
    if result is None:
        console.print(
            "[red]web_query is disabled[/red] set web_query.enabled: true "
            "in your config")
        raise typer.Exit(1)
    if json_output:
        print(json.dumps(result.to_dict(), indent=2, default=str))
        return
    _print_result(result)


@query_app.command("parse")
def query_parse(
    sql: str = typer.Argument(..., help="SQL-like query to validate."),
    json_output: bool = typer.Option(False, "--json", "-j"),
) -> None:
    """Validate a query without touching the network."""
    from jiro.query.errors import WebQueryError
    from jiro.query.parser import parse
    from jiro.query.planner import plan_query

    try:
        spec = parse(sql)
    except WebQueryError as exc:
        console.print(f"[red]{exc.code}[/red] {escape(str(exc))}")
        if exc.details.get("position") is not None:
            console.print(f"[dim]position {exc.details['position']}[/dim]")
        raise typer.Exit(1)
    plan = plan_query(spec)
    payload = {"spec": {
        "topic": spec.topic,
        "select": list(spec.select),
        "order_by": spec.order_by,
        "descending": spec.descending,
        "limit": spec.limit,
    }, "plan": plan.model_dump()}
    if json_output:
        print(json.dumps(payload, indent=2, default=str))
        return
    console.print_json(json.dumps(payload, default=str))


@query_app.command("example")
def query_example() -> None:
    """Print a valid example query."""
    console.print(EXAMPLE)


__all__ = ["query_app"]
