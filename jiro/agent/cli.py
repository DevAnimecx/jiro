"""``jiro agent`` - one command, one question, one cited report."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Optional

import typer
from rich.console import Console
from typer.core import TyperGroup

EXIT_OK = 0
EXIT_FAILURE = 1


class DefaultAgentGroup(TyperGroup):
    """Treat an unknown first token as the question for ``run``.

    This is what makes ``jiro agent "..."`` work without a subcommand, while
    keeping ``jiro agent run`` available for scripts.
    """

    def resolve_command(self, ctx: Any, args: Any) -> Any:
        try:
            return super().resolve_command(ctx, args)
        except Exception:
            return "run", self.commands["run"], args


agent_app = typer.Typer(
    cls=DefaultAgentGroup,
    help=(
        "Research a question end to end: search, read, compare, cite, remember."
    ),
    no_args_is_help=True,
    invoke_without_command=True,
)
console = Console()


@agent_app.command("run")
def agent_run(
    question: str = typer.Argument(
        ..., help="The research question, in quotes"),
    entities: int = typer.Option(
        5, "--entities", "-n", min=1, max=10,
        help="Maximum entities to compare"),
    sources: int = typer.Option(
        4, "--sources", "-s", min=1, max=10,
        help="Search results kept per entity"),
    fetch: int = typer.Option(
        2, "--fetch", "-f", min=0, max=5,
        help="Pages read in full per entity"),
    out: Optional[Path] = typer.Option(
        None, "--out", "-o",
        help="Directory for the report (default ./jiro_research)"),
    engine: str = typer.Option(
        "auto", "--engine", "-e", help="Search engine or 'auto'"),
    as_json: bool = typer.Option(
        False, "--json", help="Print the report as JSON"),
    no_memory: bool = typer.Option(
        False, "--no-memory", help="Do not read or write episodic memory"),
    no_trust: bool = typer.Option(
        False, "--no-trust", help="Do not read or update trust scores"),
    no_llm: bool = typer.Option(
        False, "--no-llm", help="Use deterministic extraction and synthesis"),
    fresh: bool = typer.Option(
        False, "--fresh", help="Ignore a cached answer and run again"),
    config: Optional[str] = typer.Option(
        None, "--config", "-c", help="Config file path"),
) -> None:
    """Run the pipeline and write ``jiro_research/<slug>.{md,json}``."""
    from jiro.agent.pipeline import AgentError
    from jiro.agent.runner import build_runtime

    out_dir = out or (Path.cwd() / "jiro_research")

    async def work():
        runtime = await build_runtime(
            config=config,
            out_dir=out_dir,
            engine=engine,
            use_memory=not no_memory,
            use_trust=not no_trust,
            use_llm=not no_llm,
        )
        try:
            report = await runtime.agent.research(
                question,
                max_entities=entities,
                results_per_entity=sources,
                fetch_top=fetch,
                use_memory=not no_memory,
                use_trust=not no_trust,
                fresh=fresh,
            )
        finally:
            await runtime.close()
        return report

    try:
        if as_json:
            report = asyncio.run(work())
        else:
            with console.status("[bold]Researching…[/bold]", spinner="dots"):
                report = asyncio.run(work())
    except AgentError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(EXIT_FAILURE)
    except KeyboardInterrupt:  # pragma: no cover - interactive
        console.print("[yellow]Interrupted.[/yellow]")
        raise typer.Exit(130)

    if as_json:
        console.print_json(json.dumps(report.to_dict(), default=str))
        return

    _render(report, out_dir)
    if not report.cited_sources():
        console.print(
            "[yellow]No cited sources. Try a narrower question or another "
            "engine.[/yellow]")
        raise typer.Exit(EXIT_FAILURE)


def _render(report: Any, out_dir: Path) -> None:
    from rich.markdown import Markdown
    from rich.table import Table

    console.print()
    title = "Jiro agent"
    if report.cached:
        title += " · cached"
    console.rule(f"[bold]{title}[/bold]")
    console.print()

    if report.answer:
        console.print(Markdown(report.answer))
        console.print()

    if report.cells:
        table = Table(show_lines=False, header_style="bold")
        table.add_column("Entity", style="bold", no_wrap=True, max_width=24)
        for attribute in report.attributes:
            table.add_column(attribute, overflow="fold", max_width=42)
        for entity in report.entities:
            row = [entity]
            for attribute in report.attributes:
                cell = report.cell(entity, attribute)
                if cell is None or not cell.value:
                    row.append("[dim]—[/dim]")
                    continue
                value = _clip(cell.value, 160)
                citations = "".join(f" [{i}]" for i in cell.sources[:3])
                marker = " [yellow]![/yellow]" if cell.contested else ""
                row.append(value + citations + marker)
            table.add_row(*row)
        console.print(table)
        console.print()

    cited = report.cited_sources() or report.sources[:10]
    if cited:
        console.print("[bold]Sources[/bold]")
        for source in cited:
            title_text = _clip(source.title or source.domain or source.url, 90)
            console.print(
                f"  [bold cyan][{source.id}][/bold cyan] {title_text}")
            console.print(f"      [dim]{source.url}[/dim]")
        console.print()

    if report.contradictions:
        console.print(
            f"[yellow]{len(report.contradictions)} cells had disagreeing "
            f"sources; see the report for alternatives.[/yellow]")
        console.print()

    console.print(
        f"[dim]{len(report.entities)} entities · "
        f"{len(report.cited_sources())} cited sources · "
        f"{report.elapsed_ms / 1000:.2f}s[/dim]")
    for kind, path in (report.artifacts or {}).items():
        if path:
            console.print(f"[dim]Saved {kind}: {path}[/dim]")
    if report.memory_id:
        console.print(f"[dim]Memory episode: {report.memory_id}[/dim]")
    if report.trust_updated:
        console.print(
            f"[dim]Trust updated: {', '.join(report.trust_updated)}[/dim]")
    console.print()


def _clip(text: str, limit: int) -> str:
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


__all__ = ["agent_app", "agent_run"]
