"""``jiro bench`` - the standard 100-query benchmark."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

import typer
from rich.console import Console
from typer.core import TyperGroup

if TYPE_CHECKING:
    from jiro.bench.runner import BenchReport

EXIT_OK = 0
EXIT_FAILURE = 1


def run_benchmark(*args: Any, **kwargs: Any) -> Any:
    """Lazy indirection so importing the CLI does not import httpx/bench runners.

    Kept as a module-level function so ``monkeypatch.setattr(
    "jiro.bench.cli.run_benchmark", ...)`` continues to work.
    """
    from jiro.bench.runner import run_benchmark as _run
    return _run(*args, **kwargs)


class DefaultBenchGroup(TyperGroup):
    """``jiro bench`` with no subcommand runs the benchmark."""

    def resolve_command(self, ctx: Any, args: Any) -> Any:
        try:
            return super().resolve_command(ctx, args)
        except Exception:
            return "run", self.commands["run"], args


bench_app = typer.Typer(
    cls=DefaultBenchGroup,
    help="Run the standard 100-query benchmark and report latency and accuracy.",
    no_args_is_help=False,
    invoke_without_command=True,
)
console = Console()


def _client(base_url: str, *, offline: bool, simulate_ms: float,
            api_key: str, engine: str, timeout: float):
    from jiro.bench.runner import HttpBenchClient, SyntheticClient
    if offline:
        return SyntheticClient(simulate_ms=simulate_ms)
    return HttpBenchClient(
        base_url, api_key=api_key, engine=engine, timeout=timeout)


def _render(report: BenchReport) -> None:
    from rich.table import Table
    table = Table(title="Jiro benchmark", header_style="bold")
    table.add_column("Metric")
    table.add_column("Value", justify="right")
    table.add_row("Backend", report.backend)
    table.add_row("Queries", str(report.queries))
    table.add_row("Passes", str(report.passes))
    table.add_row("Concurrency", str(report.concurrency))
    table.add_row("Requests", str(len(report.outcomes)))
    table.add_row("Errors", str(report.errors))
    table.add_row("p50", f"{report.p50:.1f} ms")
    table.add_row("p95", f"{report.p95:.1f} ms")
    table.add_row("p99", f"{report.p99:.1f} ms")
    table.add_row("Cache hit rate", f"{report.cache_hit_rate:.1%}")
    table.add_row("Avg citations", f"{report.avg_citations:.1f}")
    table.add_row(
        "Accuracy",
        "n/a" if report.accuracy is None else f"{report.accuracy:.1%}",
    )
    table.add_row("Cost", f"${report.cost_usd:.2f}")
    table.add_row("Elapsed", f"{report.elapsed_s:.1f} s")
    console.print(table)
    if report.backend == "synthetic":
        console.print(
            "[yellow]Synthetic run: this measures the harness, not web "
            "latency or search accuracy.[/yellow]")


def _execute(
    *,
    base_url: str,
    limit: int,
    concurrency: int,
    passes: int,
    offline: bool,
    simulate_ms: float,
    api_key: str,
    engine: str,
    timeout: float,
    as_json: bool,
    out: Optional[Path],
    allow_errors: bool,
    dry_run: bool,
) -> None:
    from jiro.bench.queries import standard_queries
    from jiro.bench.runner import write_json

    queries = standard_queries(limit=limit)
    if not queries:
        console.print("[red]No queries selected.[/red]")
        raise typer.Exit(EXIT_FAILURE)

    if dry_run:
        plan = {
            "dry_run": True,
            "backend": "synthetic" if offline else "http",
            "base_url": "" if offline else base_url,
            "queries": len(queries),
            "passes": passes,
            "requests": len(queries) * passes,
            "concurrency": concurrency,
            "engine": "synthetic" if offline else engine,
            "num": 5,
            "out": str(out) if out is not None else None,
            "note": "No requests were sent and no report was written.",
        }
        if as_json:
            console.print_json(json.dumps(plan))
        else:
            console.print(
                f"[dim]Dry run: {plan['queries']} queries x {passes} passes = "
                f"{plan['requests']} requests against {plan['backend']}; "
                "no requests sent.[/dim]")
        return

    async def work() -> BenchReport:
        client = _client(
            base_url, offline=offline, simulate_ms=simulate_ms,
            api_key=api_key, engine=engine, timeout=timeout)
        try:
            return await run_benchmark(
                client, queries, concurrency=concurrency, passes=passes,
                engine=("synthetic" if offline else engine),
                base_url=("" if offline else base_url))
        finally:
            await client.close()

    with console.status("[bold]Running benchmark…[/bold]", spinner="dots"):
        report = asyncio.run(work())

    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        write_json(report, str(out))
        console.print(f"[dim]Wrote {out}[/dim]")
    if as_json:
        console.print_json(json.dumps(report.to_dict(), default=str))
    else:
        _render(report)

    if report.errors and not allow_errors:
        console.print(
            f"[red]{report.errors} requests failed; pass --allow-errors to "
            f"keep the exit code at 0.[/red]")
        raise typer.Exit(EXIT_FAILURE)


def _options(
    base_url: str,
    limit: int,
    concurrency: int,
    passes: int,
    offline: bool,
    simulate_ms: float,
    api_key: str,
    engine: str,
    timeout: float,
    as_json: bool,
    out: Optional[Path],
    allow_errors: bool,
    dry_run: bool,
) -> None:
    _execute(
        base_url=base_url, limit=limit, concurrency=concurrency, passes=passes,
        offline=offline, simulate_ms=simulate_ms, api_key=api_key,
        engine=engine, timeout=timeout, as_json=as_json, out=out,
        allow_errors=allow_errors, dry_run=dry_run)


@bench_app.callback(invoke_without_command=True)
def bench_default(
    ctx: typer.Context,
    base_url: str = typer.Option(
        "http://127.0.0.1:8000", "--base-url", "-u",
        help="Running Jiro server"),
    limit: int = typer.Option(
        100, "--limit", "-n", min=1, max=100,
        help="Number of standard queries"),
    concurrency: int = typer.Option(
        4, "--concurrency", "-j", min=1, max=32),
    passes: int = typer.Option(
        2, "--passes", min=1, max=5,
        help="Pass 1 is fresh; pass 2 measures cache hits"),
    offline: bool = typer.Option(
        False, "--offline", help="Synthetic harness run; not web latency"),
    simulate_ms: float = typer.Option(
        0.0, "--simulate-ms", min=0.0,
        help="Per-query delay for --offline"),
    api_key: str = typer.Option("", "--api-key", help="X-API-Key for the server"),
    engine: str = typer.Option("auto", "--engine", "-e"),
    timeout: float = typer.Option(60.0, "--timeout", min=1.0),
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
    out: Optional[Path] = typer.Option(None, "--out", "-o", help="Write JSON report"),
    allow_errors: bool = typer.Option(
        False, "--allow-errors", help="Exit 0 even when requests fail"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Validate the plan and print it; send no requests"),
) -> None:
    """Run the benchmark (default command)."""
    if ctx.invoked_subcommand is not None:
        return
    _options(base_url, limit, concurrency, passes, offline, simulate_ms,
             api_key, engine, timeout, as_json, out, allow_errors, dry_run)


@bench_app.command("run")
def bench_run(
    base_url: str = typer.Option("http://127.0.0.1:8000", "--base-url", "-u"),
    limit: int = typer.Option(100, "--limit", "-n", min=1, max=100),
    concurrency: int = typer.Option(4, "--concurrency", "-j", min=1, max=32),
    passes: int = typer.Option(2, "--passes", min=1, max=5),
    offline: bool = typer.Option(False, "--offline"),
    simulate_ms: float = typer.Option(0.0, "--simulate-ms", min=0.0),
    api_key: str = typer.Option("", "--api-key"),
    engine: str = typer.Option("auto", "--engine", "-e"),
    timeout: float = typer.Option(60.0, "--timeout", min=1.0),
    as_json: bool = typer.Option(False, "--json"),
    out: Optional[Path] = typer.Option(None, "--out", "-o"),
    allow_errors: bool = typer.Option(False, "--allow-errors"),
    dry_run: bool = typer.Option(False, "--dry-run"),
) -> None:
    """Run the benchmark as an explicit subcommand."""
    _options(base_url, limit, concurrency, passes, offline, simulate_ms,
             api_key, engine, timeout, as_json, out, allow_errors, dry_run)


__all__ = ["bench_app", "bench_default", "bench_run"]
