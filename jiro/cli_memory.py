"""``jiro memory`` CLI commands.

The CLI is a first-class client of the same store the server uses: it opens the
database, builds the memory stack, performs one operation, and closes. There is
no second implementation to drift.

Set ``JIRO_MEMORY_OWNER`` to operate on an authenticated key's namespace. With
no owner, commands use the anonymous/system namespace, which is what a local
single-user install uses.
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any, Dict, Optional

import typer
from rich.console import Console
from rich.table import Table

memory_app = typer.Typer(
    help="Inspect and curate durable memory (search, trust, diff, dream).",
    no_args_is_help=True,
)
console = Console()


def _owner() -> Optional[str]:
    value = os.environ.get("JIRO_MEMORY_OWNER", "").strip()
    return value or None


async def _with_memory(action):
    from jiro.config import Settings
    from jiro.db import Database
    from jiro.memory.app import build_memory_service

    settings = Settings.load()
    db = Database(settings.db_path)
    await db.connect()
    stack = await build_memory_service(settings, db)
    if stack is None:
        console.print("[red]memory is disabled or failed to initialise[/red]")
        raise typer.Exit(1)
    try:
        return await action(stack)
    finally:
        await stack.close()
        await db.close()


def _emit(payload: Any, as_json: bool) -> None:
    if as_json:
        console.print_json(json.dumps(payload, default=str))
        return
    console.print_json(json.dumps(payload, indent=2, default=str))


@memory_app.command("search")
def search(
    query: str = typer.Argument(..., help="Text to search for"),
    scope: str = typer.Option("all", help="all|working|episodic|semantic|procedural"),
    limit: int = typer.Option(10, min=1, max=100),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON output"),
) -> None:
    """Search memory and show the score breakdown."""

    async def action(stack) -> Dict[str, Any]:
        from jiro.memory.types import MemoryType

        types = ()
        if scope != "all":
            try:
                types = (MemoryType(scope),)
            except ValueError:
                console.print(f"[red]unknown scope '{scope}'[/red]")
                raise typer.Exit(1)
        hits = await stack.service.retrieve(
            query, owner_key_id=_owner(), types=types, limit=limit)
        return {
            "query": query,
            "count": len(hits),
            "hits": [hit.to_dict() for hit in hits],
        }

    _emit(asyncio.run(_with_memory(action)), as_json)


@memory_app.command("stats")
def stats(as_json: bool = typer.Option(False, "--json")) -> None:
    """Counts, trust distribution and vector backend."""

    async def action(stack) -> Dict[str, Any]:
        owner = _owner()
        return {
            "memories": await stack.service.repo.store_stats(owner_key_id=owner),
            "trust": await stack.trust.distribution(owner_key_id=owner),
            "temporal": {
                "snapshots": await stack.temporal.count(owner_key_id=owner),
            },
            "embedding": stack.service.stats()["embedding"],
            "vector_store": stack.service.stats()["vector_store"],
        }

    _emit(asyncio.run(_with_memory(action)), as_json)


@memory_app.command("trust")
def trust(
    domain: Optional[str] = typer.Argument(None, help="Domain to inspect"),
    limit: int = typer.Option(20, min=1, max=200),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Show one domain's posterior, or the highest-trust domains."""

    async def action(stack) -> Dict[str, Any]:
        owner = _owner()
        if domain:
            return (await stack.trust.get(domain, owner_key_id=owner)).to_dict()
        return {
            "prior": stack.trust.prior,
            "distribution": await stack.trust.distribution(owner_key_id=owner),
            "domains": [
                score.to_dict()
                for score in await stack.trust.top(
                    owner_key_id=owner, limit=limit)
            ],
        }

    _emit(asyncio.run(_with_memory(action)), as_json)


@memory_app.command("timeline")
def timeline(
    url: str = typer.Argument(..., help="URL to inspect"),
    last: str = typer.Option("30d", help="Window such as 7d, 30d, or an ISO date"),
    limit: int = typer.Option(50, min=1, max=500),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Every recorded version of a URL."""
    from jiro.memory.temporal import parse_since

    async def action(stack) -> Dict[str, Any]:
        snapshots = await stack.temporal.timeline(
            url, owner_key_id=_owner(), since=parse_since(last), limit=limit)
        return {
            "url": url,
            "count": len(snapshots),
            "snapshots": [snapshot.to_dict() for snapshot in snapshots],
        }

    _emit(asyncio.run(_with_memory(action)), as_json)


@memory_app.command("diff")
def diff(
    url: str = typer.Argument(..., help="URL to diff"),
    since: str = typer.Option("30d", help="Baseline date or window"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """What changed for a URL since a date."""

    async def action(stack) -> Dict[str, Any]:
        result = await stack.temporal.diff(
            url, since=since, owner_key_id=_owner())
        return result.to_dict()

    _emit(asyncio.run(_with_memory(action)), as_json)


@memory_app.command("dream")
def dream(as_json: bool = typer.Option(False, "--json")) -> None:
    """Run consolidation now (dedupe, expire, apply retention)."""

    async def action(stack) -> Dict[str, Any]:
        report = await stack.dreamer.run(owner_key_id=_owner())
        return report.to_dict()

    payload = asyncio.run(_with_memory(action))
    if as_json:
        _emit(payload, True)
        return
    console.print(
        f"scanned {payload['scanned']}, merged {payload['merged']}, "
        f"reduction {payload['reduction_pct']}% "
        f"({payload['before']} -> {payload['after']})")
    if payload["groups"]:
        table = Table(title="Consolidated groups")
        table.add_column("canonical")
        table.add_column("merged", justify="right")
        for group in payload["groups"]:
            table.add_row(group["canonical_id"], str(len(group["merged_ids"])))
        console.print(table)


@memory_app.command("forget")
def forget(
    all_data: bool = typer.Option(False, "--all", help="Erase everything for the owner"),
    memory_id: Optional[str] = typer.Option(None, help="Erase one memory id"),
    url: Optional[str] = typer.Option(None, help="Erase snapshots and memories for a URL"),
    scope: Optional[str] = typer.Option(None, help="Erase one scope"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Physically erase memory (data minimisation)."""
    from jiro.memory.temporal import normalise_url

    if not any((all_data, memory_id, url, scope)):
        console.print("[red]pass --all, --memory-id, --url or --scope[/red]")
        raise typer.Exit(1)

    async def action(stack) -> Dict[str, Any]:
        owner = _owner()
        removed: Dict[str, int] = {}
        if memory_id:
            result = await stack.service.delete(
                memory_id, owner_key_id=owner, hard=True)
            removed["memories"] = (
                0 if result.get("already_absent")
                else (1 if result.get("deleted") else 0)
            )
        if url:
            removed["snapshots"] = await stack.temporal.forget(
                owner_key_id=owner, url=url)
            result = await stack.service.delete_source(
                source_kind="url", source_id=normalise_url(url),
                owner_key_id=owner, hard=True)
            removed["url_memories"] = int(result.get("derived_removed", 0))
        if scope:
            from jiro.memory.types import MemoryScope, ScopeKind

            try:
                kind = ScopeKind(scope)
            except ValueError:
                console.print(f"[red]unknown scope '{scope}'[/red]")
                raise typer.Exit(1)
            removed["scoped_memories"] = await stack.service.purge_scope(
                owner_key_id=owner,
                scope=MemoryScope(kind=kind, owner_key_id=owner))
        if all_data:
            removed["all_memories"] = await stack.service.purge_owner(
                owner_key_id=owner)
            removed["trust_domains"] = await stack.trust.forget(owner_key_id=owner)
            removed["snapshots"] = await stack.temporal.forget(owner_key_id=owner)
            removed["engine_rows"] = await stack.engines.forget(owner_key_id=owner)
        return {
            "removed": removed,
            "remaining": await stack.service.repo.store_stats(owner_key_id=owner),
        }

    _emit(asyncio.run(_with_memory(action)), as_json)


@memory_app.command("engines")
def engines(
    query: str = typer.Argument("", help="Query whose pattern to inspect"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Engine outcomes for a query pattern."""
    from jiro.memory.procedural import query_pattern

    async def action(stack) -> Dict[str, Any]:
        pattern = query_pattern(query)
        recommendation = await stack.engines.recommend(
            pattern, owner_key_id=_owner())
        return {
            "pattern": pattern,
            "recommendation": recommendation.to_dict() if recommendation else None,
            "stats": [
                stat.to_dict()
                for stat in await stack.engines.stats(
                    pattern, owner_key_id=_owner(), limit=20)
            ],
        }

    _emit(asyncio.run(_with_memory(action)), as_json)


__all__ = ["memory_app"]
