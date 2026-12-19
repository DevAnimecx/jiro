"""``jiro network`` - discover, register and delegate to Jiro peers."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

import typer
from rich.console import Console
from rich.table import Table

if TYPE_CHECKING:
    from jiro.a2a.discovery import PeerRegistry
    from jiro.config import Settings

network_app = typer.Typer(
    help="Agent-to-agent peers: add, list, remove, discover and delegate.",
    no_args_is_help=True,
)
console = Console()


def _when(value: float) -> str:
    if not value:
        return "-"
    return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M")


def _settings(config: Optional[str]) -> Settings:
    from jiro.config import Settings
    return Settings.load(config) if config else Settings.load()


def discover_mdns(*args, **kwargs):
    """Lazy proxy kept module-level so callers/tests can patch it."""
    from jiro.a2a.discovery import discover_mdns as _impl
    return _impl(*args, **kwargs)


def mdns_available(*args, **kwargs):
    """Lazy proxy kept module-level so callers/tests can patch it."""
    from jiro.a2a.discovery import mdns_available as _impl
    return _impl(*args, **kwargs)


async def _with_registry(action, config: Optional[str] = None):
    from jiro.a2a.discovery import PeerRegistry
    from jiro.db import Database

    settings = _settings(config)
    db = Database(settings.db_path)
    await db.connect()
    try:
        return await action(PeerRegistry(db), settings)
    finally:
        await db.close()


def _render_peers(peers: Any) -> None:
    if not peers:
        console.print(
            "[yellow]No peers yet.[/yellow] Add one with "
            "[bold]jiro network add http://127.0.0.1:8001 --role social[/bold]."
        )
        return
    table = Table("ID", "Name", "Role", "URL", "Version", "Health", "Last seen")
    for peer in peers:
        table.add_row(
            peer.id,
            peer.name,
            peer.role,
            peer.url,
            peer.version or "-",
            "[green]up[/green]" if peer.healthy else "[red]down[/red]",
            _when(peer.last_seen),
        )
    console.print(table)


@network_app.command("add", help="Register a Jiro peer by URL.")
def network_add(
    url: str = typer.Argument(..., help="Peer base URL, e.g. http://127.0.0.1:8001"),
    role: Optional[str] = typer.Option(
        None, "--role", "-r", help="Role to use for this peer"),
    name: str = typer.Option("", "--name", "-n", help="Display name"),
    no_probe: bool = typer.Option(
        False, "--no-probe", help="Register without fetching the agent card"),
    config: Optional[str] = typer.Option(None, "--config", "-c"),
) -> None:
    import httpx
    from jiro.a2a.discovery import probe
    from jiro.a2a.protocol import A2AError
    from jiro.a2a.roles import normalise_role

    async def action(registry: PeerRegistry, settings: Settings):
        card = None
        healthy = False
        if not no_probe:
            try:
                card = await probe(url, timeout=5.0)
                healthy = True
            except (A2AError, httpx.HTTPError) as exc:
                console.print(
                    f"[yellow]card unavailable[/yellow] ({exc}); "
                    "registering as unhealthy"
                )
        selected = role or (card.roles[0] if card and card.roles else "researcher")
        normalise_role(selected)
        return await registry.add(
            url, role=selected, name=name, card=card, healthy=healthy)

    peer = asyncio.run(_with_registry(action, config))
    console.print(
        f"[green]added[/green] {peer.id} {peer.url} "
        f"([bold]{peer.role}[/bold], {'up' if peer.healthy else 'down'})"
    )


@network_app.command("list", help="List registered peers.")
def network_list(
    json_output: bool = typer.Option(False, "--json", "-j"),
    config: Optional[str] = typer.Option(None, "--config", "-c"),
) -> None:
    peers = asyncio.run(_with_registry(
        lambda registry, settings: registry.list(), config))
    if json_output:
        print(json.dumps([peer.to_dict() for peer in peers], indent=2, default=str))
        return
    _render_peers(peers)


@network_app.command("remove", help="Remove a peer by id or URL.")
def network_remove(
    identifier: str = typer.Argument(..., help="Peer id or URL"),
    config: Optional[str] = typer.Option(None, "--config", "-c"),
) -> None:
    removed = asyncio.run(_with_registry(
        lambda registry, settings: registry.remove(identifier), config))
    if removed:
        console.print(f"[green]removed[/green] {identifier}")
    else:
        console.print(f"[yellow]not found[/yellow] {identifier}")
        raise typer.Exit(1)


@network_app.command("discover", help="Discover peers via mDNS and register them.")
def network_discover(
    timeout: float = typer.Option(2.5, "--timeout", min=0.2, max=30.0),
    save: bool = typer.Option(
        False, "--save", help="Register what was found in the local registry"),
    role: str = typer.Option("researcher", "--role", "-r"),
    json_output: bool = typer.Option(False, "--json", "-j"),
    config: Optional[str] = typer.Option(None, "--config", "-c"),
) -> None:
    import httpx
    from jiro.a2a.discovery import probe
    from jiro.a2a.protocol import A2AError

    urls = asyncio.run(discover_mdns(timeout))
    if not urls:
        available = mdns_available()
        if json_output:
            print(json.dumps({
                "urls": [],
                "mdns_available": available,
                "message": (
                    "mDNS unavailable: install the optional zeroconf package"
                    if not available
                    else "no Jiro instances answered on the LAN"
                ),
            }, indent=2))
            return
        if not available:
            console.print(
                "[yellow]mDNS unavailable[/yellow]: install the optional "
                "[bold]zeroconf[/bold] package, or use "
                "[bold]jiro network add <url>[/bold]."
            )
        else:
            console.print("[yellow]no Jiro instances answered on the LAN[/yellow]")
        return

    async def action(registry: PeerRegistry, settings: Settings):
        rows = []
        async with httpx.AsyncClient(timeout=5.0) as client:
            for url in urls:
                try:
                    card = await probe(url, client=client)
                    await registry.add(url, role=role, card=card, healthy=True)
                except (A2AError, httpx.HTTPError):
                    if save:
                        await registry.add(url, role=role, healthy=False)
                rows.append(url)
        return rows

    if save:
        asyncio.run(_with_registry(action, config))
    if json_output:
        print(json.dumps(urls, indent=2))
        return
    for url in urls:
        console.print(f"[green]found[/green] {url}")


@network_app.command("card", help="Fetch and print a peer's agent card.")
def network_card(
    url: str = typer.Argument(...),
    config: Optional[str] = typer.Option(None, "--config", "-c"),
) -> None:
    import httpx
    from jiro.a2a.discovery import probe
    from jiro.a2a.protocol import A2AError

    try:
        card = asyncio.run(probe(url))
    except (A2AError, httpx.HTTPError) as exc:
        console.print(f"[red]card failed[/red] {exc}")
        raise typer.Exit(1) from exc
    console.print_json(json.dumps(card.to_dict(), default=str))


@network_app.command("delegate", help="Send a task to a peer and print the result.")
def network_delegate(
    url: str = typer.Argument(..., help="Peer base URL"),
    task: str = typer.Argument(..., help="What the peer should do"),
    role: str = typer.Option("researcher", "--role", "-r"),
    sql: Optional[str] = typer.Option(None, "--sql", help="Run a web_query instead"),
    query: Optional[str] = typer.Option(None, "--query", help="Override the search query"),
    json_output: bool = typer.Option(False, "--json", "-j"),
) -> None:
    import httpx
    from jiro.a2a.delegate import A2AClient
    from jiro.a2a.protocol import A2AError, TaskRequest

    payload: dict[str, Any] = {}
    if sql:
        payload["sql"] = sql
    if query:
        payload["query"] = query

    async def action():
        return await A2AClient().delegate(
            url, TaskRequest(task=task, role=role, payload=payload))

    try:
        result = asyncio.run(action())
    except (A2AError, httpx.HTTPError) as exc:
        console.print(f"[red]delegation failed[/red] {exc}")
        raise typer.Exit(1) from exc

    if json_output:
        print(json.dumps(result.to_dict(), indent=2, default=str))
        return
    provenance = result.provenance
    console.print(
        f"[bold]{result.status}[/bold] {result.role} via "
        f"{provenance.instance if provenance else '?'} "
        f"({provenance.elapsed_ms if provenance else 0} ms)"
    )
    if result.error:
        console.print(f"[red]{result.error}[/red]")
    if provenance and provenance.sources:
        table = Table("Source")
        for source in provenance.sources[:20]:
            table.add_row(source)
        console.print(table)
    console.print_json(json.dumps(result.result, indent=2, default=str))


def __getattr__(name: str):
    if name == "normalise_url":
        from jiro.a2a.discovery import normalise_url
        return normalise_url
    raise AttributeError(name)


__all__ = ["network_app"]
