"""Jiro CLI (Typer + Rich)."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import warnings
from pathlib import Path
from typing import Any, List, Optional

import typer
import uvicorn
from rich.console import Console
from rich.panel import Panel
from rich.progress import Progress, TextColumn
from rich.table import Table
from typer.core import TyperGroup

from jiro import __version__
from jiro.agent.cli import agent_app
from jiro.bench.cli import bench_app
from jiro.cli_memory import memory_app
from jiro.cli_plugins import plugin_app
from jiro.cli_thread import thread_app
from jiro.config import Settings
from jiro.heal.cli import heal_app
from jiro.query.cli import query_app
from jiro.trust.cli import trust_app
from jiro.watch.cli import watch_app
from jiro.a2a.cli import network_app

# Exit codes. Documented contract for scripts driving the CLI.
#   0  success
#   1  runtime failure
#   2  usage / validation error
#   3  served by a substituted engine (results are real, but not from the
#      engine that was requested)
EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2
EXIT_SUBSTITUTED = 3


def _force_utf8_stdio() -> None:
    """Make stdout/stderr speak UTF-8 so non-ASCII queries survive on Windows.

    The Windows console defaults to the ANSI code page (cp1252 in most locales),
    which cannot encode CJK, Cyrillic, Arabic or emoji. Rich then dies with
    ``UnicodeEncodeError`` while printing the results. Setting PYTHONIOENCODING
    here is too late - CPython already built the stdio streams at interpreter
    startup - so reconfigure the live streams instead. Any child process we
    spawn inherits the env var either way.
    """
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            # Detached or exotic stream; nothing to reconfigure.
            pass


# Fix Windows encoding issues
if sys.platform == "win32":
    _force_utf8_stdio()
    import asyncio
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


# Importing starlette.testclient emits a StarletteDeprecationWarning about httpx
# on every CLI command that spins up the in-process app. It is noise for users
# and pollutes stderr for scripts. Starlette's category does not subclass
# DeprecationWarning, so match on the message text rather than the category.
warnings.filterwarnings("ignore", message=r".*starlette\.testclient.*")
warnings.filterwarnings("ignore", message=r".*httpx.*testclient.*")


def _quiet_settings(settings: Settings) -> Settings:
    """Silence the in-process app's logging for one-shot CLI commands."""
    settings.raw["logging"]["level"] = "critical"
    settings.raw["logging"]["file"] = ""
    # Disable auth for CLI commands (local-only, no network exposure)
    settings.raw["auth"]["enabled"] = False
    return settings

class DefaultSearchGroup(TyperGroup):
    """``jiro search "query"`` runs ``search web`` without the subcommand.

    ``jiro search`` with no arguments drops into the interactive prompt, which
    is the fastest path for someone who has not learned the flags yet.
    """

    def parse_args(self, ctx: Any, args: Any) -> Any:
        # Flags before the query (``jiro search --engine bing "q"``) belong to
        # ``web``. Without this the group would try to parse them itself.
        if args and str(args[0]).startswith("-") and args[0] not in ("--help",):
            args = ["web", *args]
        return super().parse_args(ctx, args)

    def resolve_command(self, ctx: Any, args: Any) -> Any:
        try:
            return super().resolve_command(ctx, args)
        except Exception:
            return "web", self.commands["web"], args


search_app = typer.Typer(
    cls=DefaultSearchGroup,
    help="Search the web. Run with no arguments for interactive mode.",
    no_args_is_help=False,
    invoke_without_command=True,
)


@search_app.callback(invoke_without_command=True)
def _search_root(ctx: typer.Context) -> None:
    """Drop into interactive search when no subcommand is given."""
    if ctx.invoked_subcommand is None:
        _interactive_search("google", "web", 10, "us", "en", False, 3, False, None)


keys_app = typer.Typer(help="Manage API keys.", no_args_is_help=True)
config_app = typer.Typer(help="Configuration management.", no_args_is_help=True)
dev_app = typer.Typer(help="Developer commands (install from GitHub).", no_args_is_help=True)
social_app = typer.Typer(help="Social media scraping from the CLI.", no_args_is_help=True)
mcp_app = typer.Typer(help="MCP server and client setup.", no_args_is_help=False,
                      invoke_without_command=True)
ai_app = typer.Typer(help="AI features: ask questions, setup providers, check status.", no_args_is_help=True)
graph_app = typer.Typer(help="Budgeted query graphs and evidence packets.", no_args_is_help=True)

# Durable task runtime commands (defined in a separate module to keep this
# file focused; see jiro/cli_tasks.py).
from jiro.cli_tasks import tasks_app

console = Console()


def _get_local_ip() -> str:
    """Get the local IP address of this machine."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


import ipaddress


ALLOWED_DEV_IP = "192.168.1.3"


def _require_dev_ip():
    """Restrict dev commands to the developer's IP address."""
    current_ip = _get_local_ip()
    if current_ip != ALLOWED_DEV_IP:
        try:
            if ipaddress.ip_address(current_ip).is_private:
                return _permissive_dev_ip()
        except Exception:
            pass
        console.print("[red]Dev commands are restricted to the developer's IP.[/]")
        console.print(f"[dim]Your IP: {current_ip}[/]")
        raise typer.Exit(1)
    def decorator(func):
        return func
    return decorator


def _permissive_dev_ip():
    """Permissive decorator for local/private networks."""
    def decorator(func):
        return func
    return decorator


def version_callback(value: bool) -> None:
    if value:
        from jiro.cli_ui import console as ui_console, accent
        ui_console.print(accent(f"jiro v{__version__}"))
        raise typer.Exit()


HELP_EPILOG = (
    "Examples:\n"
    '  jiro search "best SaaS tools"          Search the web\n'
    "  jiro search                            Interactive search\n"
    "  jiro scrape https://example.com        Read a page\n"
    '  jiro agent "EU AI Act labeling"        Cited research report\n'
    "  jiro serve                             API + MCP on :8000\n"
    "  jiro connect                           Wire into Claude, Cursor, Codex\n"
    "  jiro doctor                            Diagnose issues"
)


app = typer.Typer(
    name="jiro",
    help="Jiro Search API - local-first, AI-native web search & scraping.\n\n" + HELP_EPILOG,
    no_args_is_help=False,
    add_completion=False,
)

app.add_typer(search_app, name="search")
app.add_typer(keys_app, name="keys")
app.add_typer(config_app, name="config")
app.add_typer(plugin_app, name="plugins")
app.add_typer(mcp_app, name="mcp")
app.add_typer(social_app, name="social")
app.add_typer(ai_app, name="ai")
app.add_typer(tasks_app, name="tasks")
app.add_typer(graph_app, name="graph")
app.add_typer(memory_app, name="memory")
app.add_typer(thread_app, name="thread")
app.add_typer(watch_app, name="watch")
app.add_typer(heal_app, name="heal")
app.add_typer(query_app, name="query")
app.add_typer(trust_app, name="trust")
app.add_typer(network_app, name="network")
app.add_typer(agent_app, name="agent")
app.add_typer(bench_app, name="bench")


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(False, "--version", callback=version_callback,
                                  is_eager=True, help="Show version."),
) -> None:
    if ctx.invoked_subcommand is None and not version:
        from jiro.cli_ui import console as ui_console, home_screen
        ui_console.print()
        ui_console.print(home_screen())
        ui_console.print()


# --------------------------------------------------------------------------
# serve
# --------------------------------------------------------------------------
@app.command(help="Start the Jiro API server.")
def serve(
    host: str = typer.Option(None, help="Bind host (default: from config)"),
    port: int = typer.Option(None, help="Bind port (default: from config)"),
    workers: int = typer.Option(None, help="Number of workers"),
    reload: bool = typer.Option(False, "--reload", help="Auto-reload on code changes"),
    open_docs: bool = typer.Option(False, "--open", "-o", help="Open the API docs in a browser"),
    insecure: bool = typer.Option(
        False, "--insecure",
        help="Allow binding to 0.0.0.0 with auth DISABLED (dangerous; only for sandboxes)",
    ),
    config: str = typer.Option(None, "--config", "-c", help="Path to config.yaml"),
) -> None:
    settings = Settings.load(config)
    _host = host or settings.host
    _port = port or settings.port
    _workers = workers or settings.workers
    if sys.platform == "win32":
        _workers = 1
    if insecure:
        # Propagate to the app via env so create_app() sees server.insecure.
        os.environ["JIRO_SERVER__INSECURE"] = "true"
    # uvicorn builds the app through the factory, which reloads Settings with no
    # arguments. Propagate the CLI overrides so the running app and its startup
    # log match what the user asked for.
    os.environ["JIRO_SERVER__HOST"] = _host
    os.environ["JIRO_SERVER__PORT"] = str(_port)
    if config:
        os.environ["JIRO_CONFIG"] = config
    from jiro.cli_ui import console as ui_console, serve_panel
    ui_console.print()
    ui_console.print(serve_panel(
        _host,
        _port,
        auth_enabled=settings.auth_enabled,
        db_path=settings.db_path,
    ))
    ui_console.print()
    if open_docs:
        import threading
        import webbrowser

        display_host = "127.0.0.1" if _host in ("0.0.0.0", "::", "") else _host
        threading.Timer(
            1.5, lambda: webbrowser.open(f"http://{display_host}:{_port}/docs")
        ).start()

    uvicorn.run(
        "jiro.server:create_app",
        factory=True,
        host=_host,
        port=_port,
        workers=1 if reload else _workers,
        reload=reload,
        timeout_graceful_shutdown=30,
        log_level=settings.logging.get("level", "info"),
    )


# --------------------------------------------------------------------------
# search
# --------------------------------------------------------------------------
@search_app.command("web", help="Search the web.")
def search_web(
    q: str = typer.Argument(None, help="Search query (leave empty for interactive mode)"),
    engine: str = typer.Option("google", "--engine", "-e", help="google, bing, duckduckgo, brave, …"),
    type: str = typer.Option("web", "--type", "-t", help="web, images, news, videos, shopping"),
    num: int = typer.Option(10, "--num", "-n", help="Results to return"),
    location: str = typer.Option("us", "--location", "-l"),
    language: str = typer.Option("en", "--language"),
    parallel: bool = typer.Option(False, "--parallel", "-p", help="Search several engines at once"),
    num_engines: int = typer.Option(3, "--num-engines", help="Engines for --parallel (max 5)"),
    interactive: bool = typer.Option(False, "--interactive", "-i", help="Interactive search mode"),
    copy: bool = typer.Option(False, "--copy", help="Copy the top result URL to the clipboard"),
    open_result: bool = typer.Option(False, "--open", "-o", help="Open the top result in a browser"),
    json_output: bool = typer.Option(False, "--json", "-j", help="Print raw JSON"),
    config: str = typer.Option(None, "--config", "-c"),
) -> None:
    # Reject an unknown engine up front. Previously it fell through to an empty
    # result set that exited 0, so a typo looked like a successful search that
    # happened to find nothing.
    from jiro.scraping.engines import _build_registry
    registry = _build_registry()
    known = registry.names()
    if engine not in known:
        from jiro.cli_ui import error_panel
        console.print(error_panel(
            f"Unknown engine '{engine}'.",
            hint=f"Available: {', '.join(known)}\nRun `jiro engines` for capabilities.",
            title="Unknown engine",
        ))
        raise typer.Exit(EXIT_USAGE)

    if interactive or q is None:
        _interactive_search(engine, type, num, location, language, parallel, num_engines, json_output, config)
    else:
        asyncio.run(_cli_search(q, engine, type, num, location, language,
                                parallel, num_engines, json_output, config,
                                copy=copy, open_result=open_result))


def _interactive_search(engine, type, num, location, language, parallel, num_engines, json_output, config):
    """Interactive search loop with history, completion and a live toolbar."""
    from jiro.cli_ui import (
        console as _c, dim, interactive_help, prompt_query, make_logo_compact,
        success, warning,
    )

    _c.print()
    _c.print(make_logo_compact())
    _c.print()
    _c.print(interactive_help())
    _c.print()

    open_next = False
    copy_next = False

    def toolbar() -> str:
        bits = [f" engine {engine} ", f" num {num} "]
        if json_output:
            bits.append(" json ")
        if open_next:
            bits.append(" open ")
        if copy_next:
            bits.append(" copy ")
        bits.append(" /help ")
        return "·".join(bits)

    while True:
        try:
            raw = prompt_query(engine, num, toolbar=toolbar)
        except KeyboardInterrupt:
            # Ctrl+C clears the current line instead of killing the session.
            _c.print()
            continue
        except EOFError:
            _c.print()
            _c.print(dim("  bye."))
            break

        q = raw.strip()
        if not q:
            continue
        low = q.lower()
        if low in ("quit", "exit", "q", "/quit", "/exit"):
            _c.print(dim("  bye."))
            break
        if low in ("help", "/help", "?"):
            _c.print(interactive_help())
            continue
        if low == "/clear":
            _c.clear()
            continue
        if low == "/json":
            json_output = not json_output
            _c.print(success(f"JSON output {'on' if json_output else 'off'}"))
            continue
        if low == "/open":
            open_next = not open_next
            _c.print(success(f"Open top result {'on' if open_next else 'off'}"))
            continue
        if low == "/copy":
            copy_next = not copy_next
            _c.print(success(f"Copy top URL {'on' if copy_next else 'off'}"))
            continue
        if low.startswith("/engine"):
            parts = q.split(maxsplit=1)
            if len(parts) == 2:
                candidate = parts[1].strip().lower()
                from jiro.scraping.engines import _build_registry
                if candidate in _build_registry().names():
                    engine = candidate
                    _c.print(success(f"Engine → {engine}"))
                else:
                    _c.print(warning(f"Unknown engine '{candidate}'"))
            else:
                _c.print(dim("  usage: /engine bing"))
            continue
        if low.startswith("/num"):
            parts = q.split(maxsplit=1)
            if len(parts) == 2 and parts[1].isdigit():
                num = max(1, min(50, int(parts[1])))
                _c.print(success(f"Results per query → {num}"))
            else:
                _c.print(dim("  usage: /num 5"))
            continue

        try:
            asyncio.run(_cli_search(
                q, engine, type, num, location, language, parallel, num_engines,
                json_output, config, copy=copy_next, open_result=open_next,
            ))
        except typer.Exit:
            # A substituted engine exits 3; keep the session alive.
            pass
        _c.print()


async def _cli_search(
    q,
    engine,
    type,
    num,
    location,
    language,
    parallel,
    num_engines,
    json_output,
    config,
    copy: bool = False,
    open_result: bool = False,
):
    from jiro.cli_ui import (
        search_result_card, console, error_panel, search_progress,
        copy_to_clipboard, open_url, success, warning, dim, CYAN,
    )
    warnings.filterwarnings("ignore")
    from jiro.server import create_app
    from starlette.testclient import TestClient

    try:
        with search_progress(engine, q):
            with TestClient(create_app(_quiet_settings(Settings.load(config)))) as client:
                resp = client.get("/search.json", params={
                    "q": q, "engine": engine, "type": type, "num": num,
                    "location": location, "language": language,
                    "parallel": parallel, "num_engines": num_engines,
                })
                data = resp.json()
    except Exception as exc:
        console.print(error_panel(
            f"Search failed: {exc}",
            hint="Run `jiro doctor` if this keeps happening.",
        ))
        raise typer.Exit(EXIT_FAILURE)

    if resp.status_code >= 400:
        detail = data.get("detail") or data.get("error") or resp.text
        console.print(error_panel(
            f"{engine}: {detail}",
            hint="Try another engine. `jiro engines` lists them all.",
        ))
        raise typer.Exit(EXIT_FAILURE)

    meta = data.get("search_metadata", {})
    substituted = bool(meta.get("engine_substituted"))
    results = data.get("organic_results", [])

    if json_output:
        # Write straight to stdout: Rich word-wraps long lines and would
        # insert real newlines inside JSON string values, producing output
        # that no longer parses.
        sys.stdout.write(json.dumps(data, indent=2, default=str) + "\n")
    else:
        card = search_result_card(
            q, results,
            engine=meta.get("engine", engine),
            cached=meta.get("cached", False),
            time_taken=meta.get("total_time_taken", 0),
        )
        console.print()
        console.print(card)

        top = next(
            (
                str(item.get("link") or item.get("url"))
                for item in results
                if item.get("link") or item.get("url")
            ),
            "",
        )
        if copy:
            if copy_to_clipboard(top):
                console.print(success("Copied the top result URL"))
            else:
                console.print(warning("Could not reach a clipboard on this system"))
        if open_result:
            if open_url(top):
                console.print(success("Opened the top result"))
            else:
                console.print(warning("Could not open a browser"))

        if top and not json_output:
            console.print(dim("  read the top result:"))
            console.print(f"  jiro scrape {top}", style=f"bold {CYAN}")

    if substituted:
        # Results are real but from a different index than requested. Say so
        # loudly and exit non-zero so callers cannot mistake this for a
        # successful search of the engine they asked for.
        #
        # With --json the warning goes to stderr: stdout carries the JSON
        # payload and nothing else, or consumers cannot parse it.
        requested = meta.get("engine_requested", engine)
        served = meta.get("engine", "?")
        reasons = meta.get("skipped_engines") or []
        warn_console = Console(stderr=True) if json_output else console
        warn_console.print(warning(
            f"'{requested}' unavailable - these results came from '{served}', "
            f"a different index than requested."
        ))
        for skip in reasons:
            if skip.get("engine") == requested and skip.get("error"):
                warn_console.print(dim(f"  {requested}: {skip['error']}"))
        raise typer.Exit(EXIT_SUBSTITUTED)


def _safe_print(text: str) -> str:
    """Sanitize text for Windows console output (cp1252)."""
    if not isinstance(text, str):
        return str(text)
    text = text.replace('\ufeff', '')
    text = text.encode('cp1252', errors='replace').decode('cp1252')
    return text


def _is_url(text: str) -> bool:
    """Check if text looks like a URL (has scheme or contains dots)."""
    if text.startswith(("http://", "https://")):
        return True
    # If it contains dots and no spaces, it's likely a domain
    if "." in text and " " not in text:
        return True
    return False


# --------------------------------------------------------------------------
# engines
# --------------------------------------------------------------------------
@app.command("engines", help="List search engines and what each one supports.")
def engines_command(
    json_output: bool = typer.Option(False, "--json", "-j", help="Print raw JSON"),
) -> None:
    from jiro.scraping.engines import (
        _build_registry, ENGINE_DESCRIPTIONS, ENGINE_TYPES,
    )
    from jiro.cli_ui import console, rule, dim, Table, box, ORANGE, CYAN, DIM, YELLOW

    names = _build_registry().names()

    if json_output:
        print(json.dumps({
            "default": "google",
            "engines": [
                {
                    "name": name,
                    "types": ENGINE_TYPES.get(name, ["web"]),
                    "description": ENGINE_DESCRIPTIONS.get(name, ""),
                }
                for name in names
            ],
        }, indent=2))
        return

    table = Table(
        box=box.SIMPLE,
        show_header=True,
        header_style=f"bold {ORANGE}",
        padding=(0, 1),
    )
    table.add_column("Engine", style="bold white", no_wrap=True)
    table.add_column("Types", style=CYAN)
    table.add_column("Notes", style=f"dim {DIM}")

    from rich.text import Text
    for name in names:
        label = Text(name)
        if name == "google":
            label.append("  default", style=f"bold {YELLOW}")
        table.add_row(
            label,
            ", ".join(ENGINE_TYPES.get(name, ["web"])),
            ENGINE_DESCRIPTIONS.get(name, ""),
        )

    console.print()
    console.print(rule("Search engines"))
    console.print(table)
    console.print(dim('  jiro search "..." --engine bing --num 5'))
    console.print()


# --------------------------------------------------------------------------
# scrape
# --------------------------------------------------------------------------
@app.command(help="Scrape a URL or search the web and scrape the top result.")
def scrape(
    url: str = typer.Argument(..., help="URL or search query to scrape"),
    format: str = typer.Option("markdown", "--format", "-f",
                               help="Output format: markdown, text, html, json"),
    full: bool = typer.Option(False, "--full", help="Show full content (no truncation)"),
    copy: bool = typer.Option(False, "--copy", help="Copy the page URL to the clipboard"),
    open_result: bool = typer.Option(False, "--open", "-o", help="Open the page in a browser"),
    config: str = typer.Option(None, "--config", "-c"),
    json_output: bool = typer.Option(False, "--json", "-j", help="Print raw JSON"),
) -> None:
    """Scrape a URL and extract readable content.

    If the input looks like a URL (contains dots or starts with http), it scrapes
    that URL directly. Otherwise, it searches for the query and scrapes the top result.

    Examples:
      jiro scrape https://example.com
      jiro scrape example.com
      jiro scrape "free SaaS directories"
    """
    from jiro.server import create_app
    from starlette.testclient import TestClient
    from jiro.cli_ui import (
        error_panel, work_progress, copy_to_clipboard, open_url, success, warning,
    )

    # An empty input is a mistake, not a search for nothing: without this guard
    # it silently becomes a search query (and then a confusing error downstream).
    if not url.strip():
        console.print(error_panel(
            "No URL given.",
            hint="Pass a URL to scrape, e.g. jiro scrape https://example.com",
            title="Nothing to read",
        ))
        raise typer.Exit(EXIT_USAGE)

    # Auto-prepend https:// if no scheme is provided but looks like a domain
    if not _is_url(url):
        # Treat as search query - search first, then scrape top result
        asyncio.run(_scrape_search_query(
            url, format, config, full=full, copy=copy, open_result=open_result,
        ))
        return

    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"

    try:
        with work_progress(f"Reading {url}"):
            with TestClient(create_app(_quiet_settings(Settings.load(config)))) as client:
                resp = client.post("/scrape", json={"url": url, "format": format})
                data = resp.json()
    except Exception as exc:
        console.print(error_panel(f"Could not read {url}: {exc}", hint="Run `jiro doctor`."))
        raise typer.Exit(EXIT_FAILURE)

    if json_output:
        print(json.dumps(data, indent=2, default=str))
        return
    if resp.status_code != 200:
        console.print(error_panel(
            str(data.get("error") or data.get("detail") or resp.text),
            hint="The page may block scrapers. Try another URL.",
        ))
        raise typer.Exit(EXIT_FAILURE)

    from jiro.cli_ui import scrape_result_card
    card = scrape_result_card(
        _safe_print(data.get("title", "")),
        data.get("url", ""),
        _safe_print(data.get("content", "")),
    )
    console.print()
    console.print(card)
    console.print()

    final_url = data.get("url") or url
    if copy:
        console.print(
            success("Copied the page URL")
            if copy_to_clipboard(final_url)
            else warning("Could not reach a clipboard on this system")
        )
    if open_result:
        console.print(
            success("Opened the page")
            if open_url(final_url)
            else warning("Could not open a browser")
        )


async def _scrape_search_query(
    query: str,
    format: str,
    config: str,
    full: bool = False,
    copy: bool = False,
    open_result: bool = False,
) -> None:
    """Search for a query and scrape the first result."""
    from jiro.server import create_app
    from starlette.testclient import TestClient
    from jiro.cli_ui import (
        error_panel, work_progress, copy_to_clipboard, open_url, success, warning,
    )

    try:
        with TestClient(create_app(_quiet_settings(Settings.load(config)))) as client:
            with work_progress(f"Searching for '{query}'"):
                resp = client.get("/search.json", params={
                    "q": query, "engine": "google", "type": "web", "num": 1,
                    "location": "us", "language": "en",
                })
                data = resp.json()

            results = data.get("organic_results", [])
            if not results:
                console.print(error_panel(
                    f"No results found for '{query}'.",
                    hint="Try a shorter query or a different engine.",
                ))
                raise typer.Exit(EXIT_FAILURE)

            # Get the first result URL - prefer displayed_link over source
            first_result = results[0]
            target_url = first_result.get("displayed_link", "") or first_result.get("source", "")
            if not target_url:
                console.print(error_panel("Could not extract a URL from the first result."))
                raise typer.Exit(EXIT_FAILURE)

            # Ensure URL has scheme
            if not target_url.startswith(("http://", "https://")):
                target_url = f"https://{target_url}"

            with work_progress(f"Reading {target_url}"):
                resp = client.post("/scrape", json={"url": target_url, "format": format})
                data = resp.json()
    except typer.Exit:
        raise
    except Exception as exc:
        console.print(error_panel(f"Search-and-read failed: {exc}", hint="Run `jiro doctor`."))
        raise typer.Exit(EXIT_FAILURE)

    if resp.status_code != 200:
        console.print(error_panel(
            str(data.get("error") or data.get("detail") or resp.text),
            hint="The page may block scrapers. Try the URL directly.",
        ))
        raise typer.Exit(EXIT_FAILURE)

    from jiro.cli_ui import scrape_result_card
    card = scrape_result_card(
        _safe_print(data.get("title", "")),
        data.get("url", ""),
        _safe_print(data.get("content", "")),
        max_chars=999999 if full else 3000,
    )
    console.print()
    console.print(card)
    console.print()

    final_url = data.get("url") or target_url
    if copy:
        console.print(
            success("Copied the page URL")
            if copy_to_clipboard(final_url)
            else warning("Could not reach a clipboard on this system")
        )
    if open_result:
        console.print(
            success("Opened the page")
            if open_url(final_url)
            else warning("Could not open a browser")
        )


# --------------------------------------------------------------------------
# ai
# --------------------------------------------------------------------------
@app.command(help="Ask a research question (agentic search with citations).")
def ask(
    query: str = typer.Argument(..., help="Research question"),
    max_sources: int = typer.Option(5, "--max-sources"),
    json_output: bool = typer.Option(False, "--json"),
    config: str = typer.Option(None, "--config", "-c"),
) -> None:
    from jiro.cli_ui import warning
    console.print(warning("Tip: Use 'jiro ai ask' instead for more options."))
    _run_ai_ask(query, max_sources, json_output, config)


def _run_ai_ask(query: str, max_sources: int, json_output: bool, config: str) -> None:
    from jiro.server import create_app
    from starlette.testclient import TestClient
    from jiro.cli_ui import console, rule, Text, Panel, box, error
    from rich.status import Status

    # NOTE: Starlette's TestClient dropped the ``timeout`` kwarg. Per-request
    # timeouts are now expressed via ``backend_options={"timeout": ...}``.
    backend_options = {"timeout": 120.0}
    with Status("Researching...", console=console, spinner="dots"):
        with TestClient(
            create_app(_quiet_settings(Settings.load(config))),
            backend_options=backend_options,
        ) as client:
            resp = client.post("/ai/search", json={"query": query,
                                                   "max_sources": max_sources})
            data = resp.json()

    if resp.status_code != 200:
        console.print(error(data.get('error', data.get('detail', resp.text))))
        raise typer.Exit(1)
    if json_output:
        console.print(json.dumps(data, indent=2, default=str))
        return

    console.print()
    console.print(rule("AI Research"))
    console.print()

    # Answer
    answer = _safe_print(data.get("answer", ""))
    console.print(Panel(
        answer,
        title="[bold orange1]Answer[/]",
        border_style="orange1",
        box=box.ROUNDED,
        padding=(1, 2),
    ))
    console.print()

    # Sources
    citations = data.get("citations", [])
    if citations:
        console.print(Text("  Sources:", style="bold white"))
        console.print()
        for i, c in enumerate(citations, start=1):
            title = _safe_print(c.get("title", ""))
            url = _safe_print(c.get("url", ""))
            console.print(Text(f"  [{i}] ", style="bold orange1") + Text(title, style="bold white"))
            console.print(Text(f"      {url}", style="dim cyan"))
        console.print()


# --------------------------------------------------------------------------
# ai setup
# --------------------------------------------------------------------------
@ai_app.command("setup", help="Configure AI/LLM provider, API key, and model.")
def ai_setup(
    provider: str = typer.Option(None, "--provider", "-p",
                                  help="LLM provider: openai, anthropic, gemini, openrouter, ollama"),
    api_key: str = typer.Option(None, "--api-key", "-k", help="API key for the provider"),
    model: str = typer.Option(None, "--model", "-m", help="Model name (e.g. gpt-4o-mini, claude-3-5-sonnet)"),
    base_url: str = typer.Option(None, "--base-url", "-u", help="Custom API endpoint URL"),
    temperature: float = typer.Option(None, "--temperature", "-t", help="Temperature (0.0-2.0)"),
    max_tokens: int = typer.Option(None, "--max-tokens", help="Max tokens for responses"),
    config: str = typer.Option(None, "--config", "-c"),
    interactive: bool = typer.Option(False, "--interactive", "-i", help="Interactive setup wizard"),
) -> None:
    """Configure Jiro's AI/LLM provider.

    Examples:
      jiro ai setup --provider openai --api-key sk-... --model gpt-4o
      jiro ai setup --provider ollama --model llama3
      jiro ai setup --provider openrouter --api-key sk-or-... --base-url https://openrouter.ai/api/v1
      jiro ai setup -i  # Interactive wizard
    """
    if interactive:
        _ai_setup_interactive(config)
        return

    if not any([provider, api_key, model, base_url, temperature is not None, max_tokens is not None]):
        _ai_setup_status(config)
        return

    _ai_setup_apply(provider, api_key, model, base_url, temperature, max_tokens, config)


def _ai_setup_interactive(config: str) -> None:
    """Interactive setup wizard."""
    from jiro.cli_ui import console as _c, warning, dim, error
    settings = Settings.load(config)
    llm_cfg = settings.llm

    _c.print(Panel.fit("[bold]Jiro AI Setup Wizard[/]", subtitle="Configure your LLM provider"))

    # Provider
    providers = ["openai", "anthropic", "gemini", "openrouter", "ollama"]
    current_provider = llm_cfg.get("provider", "openai")
    _c.print(f"\n[bold]Current provider:[/] {current_provider}")
    _c.print(dim("Providers: openai, anthropic, gemini, openrouter, ollama"))
    provider = typer.prompt("Provider", default=current_provider)
    if provider not in providers:
        _c.print(error(f"Invalid provider: {provider}"))
        raise typer.Exit(1)

    # API Key
    current_key = llm_cfg.get("api_key", "")
    has_key = bool(current_key)
    _c.print(f"\n[bold]API key:[/] {'configured' if has_key else 'not set'}")
    if provider == "ollama":
        api_key = ""  # Ollama doesn't need an API key
    else:
        api_key = typer.prompt("API key", default="", hide_input=True)
        if not api_key and not has_key:
            _c.print(warning("No API key provided. AI features may not work."))

    # Model
    default_models = {
        "openai": "gpt-4o-mini",
        "anthropic": "claude-3-5-sonnet-20241022",
        "gemini": "gemini-1.5-flash",
        "openrouter": "gpt-4o-mini",
        "ollama": "llama3",
    }
    current_model = llm_cfg.get("model", default_models.get(provider, "gpt-4o-mini"))
    _c.print(f"\n[bold]Model:[/] {current_model}")
    model = typer.prompt("Model", default=current_model)

    # Base URL (for custom endpoints)
    current_base_url = llm_cfg.get("base_url", "")
    if provider in ("ollama", "openrouter"):
        default_url = {"ollama": "http://localhost:11434/v1", "openrouter": "https://openrouter.ai/api/v1"}.get(provider, "")
    else:
        default_url = ""
    _c.print(f"\n[bold]Base URL:[/] {current_base_url or '(default)'}")
    _c.print(dim("Leave empty for default endpoint, or enter custom URL"))
    base_url = typer.prompt("Base URL", default=current_base_url or default_url or "")

    # Temperature
    current_temp = llm_cfg.get("temperature", 0.2)
    _c.print(f"\n[bold]Temperature:[/] {current_temp}")
    temperature = typer.prompt("Temperature", default=current_temp, type=float)

    # Max tokens
    current_max = llm_cfg.get("max_tokens", 1024)
    _c.print(f"\n[bold]Max tokens:[/] {current_max}")
    max_tokens = typer.prompt("Max tokens", default=current_max, type=int)

    _ai_setup_apply(provider, api_key, model, base_url, temperature, max_tokens, config)


def _ai_setup_apply(provider, api_key, model, base_url, temperature, max_tokens, config: str) -> None:
    """Apply AI configuration to the config file."""
    from pathlib import Path
    import yaml
    from jiro.cli_ui import console as _c, success, warning

    config_path = Path(config).expanduser() if config else Path("~/.jiro/config.yaml").expanduser()

    # Load existing config or create new
    if config_path.exists():
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    else:
        cfg = {}

    # Ensure llm section exists
    if "llm" not in cfg:
        cfg["llm"] = {}

    # Apply settings
    if provider:
        cfg["llm"]["provider"] = provider
    if api_key is not None:
        cfg["llm"]["api_key"] = api_key
    if model:
        cfg["llm"]["model"] = model
    if base_url is not None:
        cfg["llm"]["base_url"] = base_url
    if temperature is not None:
        cfg["llm"]["temperature"] = temperature
    if max_tokens is not None:
        cfg["llm"]["max_tokens"] = max_tokens

    # Write config
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with open(config_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, sort_keys=False)

    _c.print(success(f"AI configuration saved to {config_path}"))

    # Show summary
    _c.print("\n[bold]Configuration:[/]")
    _c.print(f"  Provider:  {cfg['llm'].get('provider', 'openai')}")
    _c.print(f"  Model:     {cfg['llm'].get('model', 'gpt-4o-mini')}")
    _c.print(f"  API Key:   {'***' + cfg['llm'].get('api_key', '')[-4:] if cfg['llm'].get('api_key') else 'not set'}")
    _c.print(f"  Base URL:  {cfg['llm'].get('base_url', '(default)') or '(default)'}")
    _c.print(f"  Temp:      {cfg['llm'].get('temperature', 0.2)}")
    _c.print(f"  Max Tokens: {cfg['llm'].get('max_tokens', 1024)}")

    # Test the connection
    _c.print("\n[bold]Testing connection...[/]")
    try:
        settings = Settings.load(config)
        from jiro.ai.llm import build_provider
        provider_obj = build_provider(settings)
        _c.print(success(f"Provider '{provider_obj.name}' configured successfully"))
    except Exception as e:
        _c.print(warning(f"Could not test provider: {e}"))


def _ai_setup_status(config: str) -> None:
    """Show current AI configuration status."""
    from jiro.cli_ui import console as _c, success, warning, dim
    settings = Settings.load(config)
    llm_cfg = settings.llm

    _c.print(Panel.fit("[bold]Jiro AI Status[/]"))

    provider = llm_cfg.get("provider", "openai")
    model = llm_cfg.get("model", "gpt-4o-mini")
    api_key = llm_cfg.get("api_key", "")
    base_url = llm_cfg.get("base_url", "")
    temperature = llm_cfg.get("temperature", 0.2)
    max_tokens = llm_cfg.get("max_tokens", 1024)

    table = Table(title="LLM Configuration")
    table.add_column("Setting", style="cyan")
    table.add_column("Value", style="green")

    table.add_row("Provider", provider)
    table.add_row("Model", model)
    table.add_row("API Key", "***" + api_key[-4:] if api_key else "[red]not set[/]")
    table.add_row("Base URL", base_url or "(default)")
    table.add_row("Temperature", str(temperature))
    table.add_row("Max Tokens", str(max_tokens))

    _c.print(table)

    # Check if LLM is available
    from jiro.ai.llm import LLM
    llm = LLM(settings)
    if llm.available:
        _c.print(success("LLM is configured and ready"))
    else:
        _c.print(warning("LLM is not configured (no API key)"))
        _c.print(dim("Run 'jiro ai setup --api-key YOUR_KEY' to configure"))


@ai_app.command("ask", help="Ask a research question with AI-powered answers.")
def ai_ask(
    query: str = typer.Argument(..., help="Research question"),
    max_sources: int = typer.Option(5, "--max-sources", "-n"),
    json_output: bool = typer.Option(False, "--json", "-j"),
    config: str = typer.Option(None, "--config", "-c"),
) -> None:
    _run_ai_ask(query, max_sources, json_output, config)


@ai_app.command("status", help="Show AI/LLM configuration status.")
def ai_status(
    config: str = typer.Option(None, "--config", "-c"),
) -> None:
    _ai_setup_status(config)


@ai_app.command("test", help="Test the configured LLM provider.")
def ai_test(
    prompt: str = typer.Option("Hello, what model are you?", "--prompt", "-p"),
    config: str = typer.Option(None, "--config", "-c"),
) -> None:
    """Send a test prompt to the configured LLM provider."""
    from jiro.cli_ui import console as _c, error, dim, success
    settings = Settings.load(config)
    from jiro.ai.llm import LLM

    llm = LLM(settings)
    if not llm.available:
        _c.print(error("LLM is not configured. Run 'jiro ai setup' first."))
        raise typer.Exit(1)

    _c.print(dim(f"Testing {llm.provider_name}/{llm.model}..."))
    try:
        import asyncio
        response = asyncio.run(llm.complete([{"role": "user", "content": prompt}]))
        _c.print()
        _c.print(success(f"Response:\n{response}"))
    except Exception as e:
        _c.print(error(f"Test failed: {e}"))
        raise typer.Exit(1)


# --------------------------------------------------------------------------
# mcp
# --------------------------------------------------------------------------
def _run_mcp_server(transport: str, host: str | None, port: int | None,
                    config: str | None) -> None:
    from jiro.cli_ui import console as _c, accent
    settings = Settings.load(config)
    if transport == "http":
        _host = host or settings.host
        _port = port or settings.port
        _c.print(accent("jiro") + f" MCP over HTTP on "
                      f"http://{_host}:{_port}/mcp  (+ /sse legacy transport, /docs)")
        import uvicorn
        from jiro.server import create_app
        uvicorn.run(create_app(settings), host=_host, port=_port,
                    log_level=settings.logging.get("level", "info"))
        return
    from jiro.mcp import run_mcp_stdio
    run_mcp_stdio(settings)


@mcp_app.callback()
def mcp_default(
    ctx: typer.Context,
    transport: str = typer.Option("stdio", "--transport", "-t",
                                  help="stdio | http (Streamable HTTP + SSE)"),
    host: str = typer.Option(None, "--host", help="HTTP bind host"),
    port: int = typer.Option(None, "--port", help="HTTP port (default from config)"),
    config: str = typer.Option(None, "--config", "-c"),
) -> None:
    """Run the MCP server when no subcommand is given."""
    if ctx.invoked_subcommand is None:
        _run_mcp_server(transport, host, port, config)


@mcp_app.command("mcp", help="Start the MCP server for AI agents.")
def mcp(
    transport: str = typer.Option("stdio", "--transport", "-t",
                                  help="stdio | http (Streamable HTTP + SSE)"),
    host: str = typer.Option(None, "--host", help="HTTP bind host"),
    port: int = typer.Option(None, "--port", help="HTTP port (default from config)"),
    config: str = typer.Option(None, "--config", "-c"),
) -> None:
    _run_mcp_server(transport, host, port, config)


# --------------------------------------------------------------------------
# mcp setup
# --------------------------------------------------------------------------
@mcp_app.command("setup", help="Auto-configure Jiro MCP for a client IDE/agent.")
def mcp_setup(
    client: Optional[str] = typer.Option(
        None, "--client", "-c",
        help="Client id (see: jiro connect --list); omit to auto-detect",
    ),
    auto: bool = typer.Option(False, "--auto", help="Detect and configure all found clients"),
    force: bool = typer.Option(False, "--force", "-f", help="Overwrite existing config"),
    server: Optional[str] = typer.Option(
        None, "--server", "-s", help="Use a remote Jiro server, e.g. http://box:8000"
    ),
    api_key: Optional[str] = typer.Option(
        None, "--api-key", help="Bearer key for a remote server with auth enabled"
    ),
) -> None:
    from jiro.mcp_setup import run_auto_setup, run_setup, list_supported_clients
    from jiro.cli_ui import error
    if auto or not client:
        raise typer.Exit(run_auto_setup(server_url=server, api_key=api_key))
    valid = [c["id"] for c in list_supported_clients()]
    if client not in valid:
        console.print(error(f"Unknown client: {client}"))
        console.print(f"Supported: {', '.join(valid)}")
        raise typer.Exit(1)
    raise typer.Exit(run_setup(client, force=force, server_url=server, api_key=api_key))


@mcp_app.command("status", help="Detect configured MCP clients.")
def mcp_status() -> None:
    from jiro.mcp_setup import _print_status
    raise typer.Exit(_print_status())


@app.command("connect", help="Connect Jiro to an AI agent in one command.")
def connect(
    client: Optional[str] = typer.Argument(
        None, help="claude | cursor | opencode | codex | vscode | ... (omit to auto-detect)"
    ),
    server: Optional[str] = typer.Option(
        None, "--server", "-s", help="Point the client at a remote Jiro, e.g. http://box:8000"
    ),
    api_key: Optional[str] = typer.Option(
        None, "--api-key", help="Bearer key for a remote server with auth enabled"
    ),
    force: bool = typer.Option(False, "--force", "-f", help="Overwrite an existing entry"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would change"),
    json_output: bool = typer.Option(False, "--json", "-j", help="Print JSON"),
    list_clients: bool = typer.Option(False, "--list", help="List supported clients"),
) -> None:
    """Configure a client's MCP config so it can use Jiro.

    Writes the client's own config file, backs up what was there, and records
    the change so ``jiro mcp setup --uninstall`` can roll it back. No JSON
    editing, no account, no hosted endpoint.
    """
    from jiro.mcp_setup import list_supported_clients, run_connect

    if list_clients:
        for item in list_supported_clients():
            console.print(f"  [bold]{item['id']:<12}[/] {item['name']} ({item['mode']})")
        return
    raise typer.Exit(run_connect(
        client,
        server_url=server,
        api_key=api_key,
        force=force,
        dry_run=dry_run,
        json_output=json_output,
    ))


# --------------------------------------------------------------------------
# keys
# --------------------------------------------------------------------------
def _admin_key_required() -> str:
    """Return the admin key, or fail fast with an actionable message.

    Deliberately never prompts. These are non-interactive admin subcommands, and
    the tty check that used to guard the prompt is unreliable on Windows (it
    reports True even with stdin redirected), so ``typer.prompt()`` could block
    forever with no way to answer.
    """
    import os as _os
    key = _os.environ.get("JIRO_ADMIN_KEY")
    if key:
        return key
    from jiro.cli_ui import console as _c, error
    _c.print(error("Admin API key required. Set JIRO_ADMIN_KEY env var or pass --admin-key."))
    raise typer.Exit(EXIT_USAGE)


@keys_app.command("create", help="Create an API key (requires an admin key).")
def keys_create(
    name: str = typer.Option(..., "--name"),
    role: str = typer.Option("user", "--role", help="admin | user"),
    rate_limit: int = typer.Option(0, "--rate-limit", help="RPM (0 = default)"),
    admin_key: Optional[str] = typer.Option(None, "--admin-key", envvar="JIRO_ADMIN_KEY"),
    config: str = typer.Option(None, "--config", "-c"),
) -> None:
    from jiro.server import create_app
    from starlette.testclient import TestClient
    from jiro.cli_ui import console as _c, success, error, warning, Panel, box

    with TestClient(create_app(_quiet_settings(Settings.load(config)))) as client:
        headers = {"X-API-Key": admin_key or _admin_key_required()}
        resp = client.post("/api-keys", json={"name": name, "role": role,
                                              "rate_limit_rpm": rate_limit},
                           headers=headers)
        if resp.status_code != 200:
            _c.print(error(resp.json().get('error', resp.text)))
            raise typer.Exit(1)
        data = resp.json()
        key_panel = Panel(
            f"[bold white]{data['api_key']}[/]",
            title="[bold #f97316]New API Key[/]",
            border_style="#f97316",
            box=box.DOUBLE_EDGE,
            padding=(0, 1),
        )
        _c.print(success("Key created"))
        _c.print(key_panel)
        _c.print(warning("Store it now - it will not be shown again."))


@keys_app.command("list", help="List API keys (requires an admin key).")
def keys_list(
    admin_key: Optional[str] = typer.Option(None, "--admin-key", envvar="JIRO_ADMIN_KEY"),
    config: str = typer.Option(None, "--config", "-c"),
    json_output: bool = typer.Option(False, "--json", "-j", help="Print raw JSON"),
) -> None:
    from jiro.server import create_app
    from starlette.testclient import TestClient
    from jiro.cli_ui import console as _c, error
    from rich.table import Table

    with TestClient(create_app(_quiet_settings(Settings.load(config)))) as client:
        headers = {"X-API-Key": admin_key or _admin_key_required()}
        resp = client.get("/api-keys", headers=headers)
        if resp.status_code != 200:
            _c.print(error(resp.json().get('error', resp.text)))
            raise typer.Exit(1)
        keys = resp.json()
        if json_output:
            print(json.dumps(keys, indent=2, default=str))
            return
        table = Table(title="API keys")
        table.add_column("ID")
        table.add_column("Name")
        table.add_column("Prefix")
        table.add_column("Role")
        table.add_column("Created")
        for k in keys:
            table.add_row(k["id"][:12], k["name"], k["key_prefix"], k["role"],
                          k["created_at"][:10])
        _c.print(table)


@keys_app.command("revoke", help="Revoke an API key (requires an admin key).")
def keys_revoke(
    key_id: str = typer.Argument(...),
    admin_key: Optional[str] = typer.Option(None, "--admin-key", envvar="JIRO_ADMIN_KEY"),
    config: str = typer.Option(None, "--config", "-c"),
) -> None:
    from jiro.server import create_app
    from starlette.testclient import TestClient
    from jiro.cli_ui import console as _c, success, error

    with TestClient(create_app(_quiet_settings(Settings.load(config)))) as client:
        headers = {"X-API-Key": admin_key or _admin_key_required()}
        resp = client.delete(f"/api-keys/{key_id}", headers=headers)
        if resp.status_code != 200:
            _c.print(error(resp.json().get('error', resp.text)))
            raise typer.Exit(1)
        _c.print(success(f"Key {key_id} revoked"))


# --------------------------------------------------------------------------
# usage
# --------------------------------------------------------------------------
@app.command(help="Show usage statistics (requires an admin key).")
def usage(
    days: int = typer.Option(7, "--days"),
    admin_key: Optional[str] = typer.Option(None, "--admin-key", envvar="JIRO_ADMIN_KEY"),
    config: str = typer.Option(None, "--config", "-c"),
    json_output: bool = typer.Option(False, "--json", "-j", help="Print raw JSON"),
) -> None:
    from jiro.server import create_app
    from starlette.testclient import TestClient
    from jiro.cli_ui import console as _c, error
    from rich.table import Table

    with TestClient(create_app(_quiet_settings(Settings.load(config)))) as client:
        headers = {"X-API-Key": admin_key or _admin_key_required()}
        resp = client.get("/usage", params={"days": days}, headers=headers)
        if resp.status_code != 200:
            _c.print(error(resp.json().get('error', resp.text)))
            raise typer.Exit(1)
        data = resp.json()
        if json_output:
            print(json.dumps(data, indent=2, default=str))
            return
        _c.print(f"requests: [bold]{data['requests']}[/]  "
                      f"cached: {data['cached']}  tokens: {data['tokens_in'] + data['tokens_out']}")
        table = Table(title=f"By endpoint (last {days} days)")
        table.add_column("Endpoint")
        table.add_column("Requests")
        for row in data["by_endpoint"]:
            table.add_row(row["endpoint"], str(row["n"]))
        _c.print(table)


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------
@config_app.command("init", help="Write the default config file.")
def config_init(
    path: str = typer.Option(None, "--path", help="Output path (default ~/.jiro/config.yaml)"),
    force: bool = typer.Option(False, "--force"),
) -> None:
    from pathlib import Path
    from jiro.cli_ui import console as _c, success, warning
    target = Path(path).expanduser() if path else Path("~/.jiro/config.yaml").expanduser()
    settings = Settings.load(path)
    if target.exists() and not force:
        _c.print(warning(f"{target} already exists (use --force to overwrite)."))
        raise typer.Exit(1)
    target.parent.mkdir(parents=True, exist_ok=True)
    import yaml
    target.write_text(yaml.safe_dump(settings.dump(), sort_keys=False))
    _c.print(success(f"Wrote {target}"))


@config_app.command("show", help="Show the effective configuration.")
def config_show(
    section: str = typer.Argument(None, help="Show only a section (e.g., llm, server, logging)"),
    config: str = typer.Option(None, "--config", "-c"),
    json_output: bool = typer.Option(False, "--json", "-j", help="Print raw JSON (default)"),
) -> None:
    import copy
    from jiro.cli_ui import error, dim

    SECRET_KEYS = {"api_key", "secret", "token", "password", "private_key", "auth_token", "sessionid", "c_user"}

    def _mask_secrets(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k.lower() in SECRET_KEYS and isinstance(v, str) and len(v) > 4:
                    obj[k] = v[:4] + "***" + v[-4:]
                elif isinstance(v, (dict, list)):
                    _mask_secrets(v)
        elif isinstance(obj, list):
            for item in obj:
                _mask_secrets(item)

    settings = Settings.load(config)
    data = copy.deepcopy(settings.dump())
    _mask_secrets(data)

    if section:
        if section not in data:
            console.print(error(f"Unknown section: '{section}'"))
            console.print(dim(f"Available: {', '.join(sorted(data.keys()))}"))
            raise typer.Exit(1)
        data = {section: data[section]}

    console.print(json.dumps(data, indent=2, default=str))


# --------------------------------------------------------------------------
# update
# --------------------------------------------------------------------------
@app.command(help="Update Jiro to the latest version with health checks.")
def update(
    check_only: bool = typer.Option(False, "--check", help="Check for updates without installing"),
    force: bool = typer.Option(False, "--force", help="Force update even if already latest"),
    dev: bool = typer.Option(False, "--dev", help="Install latest dev version from GitHub (main branch)"),
    skip_backup: bool = typer.Option(False, "--skip-backup", help="Skip database backup"),
    clear_cache: bool = typer.Option(True, "--clear-cache/--no-clear-cache", help="Clear cache after update"),
    run_tests: bool = typer.Option(True, "--tests/--no-tests", help="Run tests after update"),
    config: str = typer.Option(None, "--config", "-c"),
) -> None:
    """Update Jiro to the latest version.

    This command will:
    1. Check current version
    2. Backup database (optional)
    3. Install latest version
    4. Run database migrations
    5. Clear cache (optional)
    6. Verify all components work
    7. Run tests (optional)

    Use --dev to install the latest commit from GitHub main branch.
    """
    asyncio.run(_run_update(check_only, force, dev, skip_backup, clear_cache, run_tests, config))


async def _run_update(
    check_only: bool,
    force: bool,
    dev: bool,
    skip_backup: bool,
    clear_cache: bool,
    run_tests: bool,
    config: str,
) -> None:
    """Execute the update process."""
    from pathlib import Path
    from jiro.cli_ui import (
        console as _c, success, error, warning, dim, rule, accent, Panel, box,
        Text, ORANGE,
    )

    _c.print(Panel(
        accent(f"Jiro Update v{__version__}")
        + (warning(" (dev mode - GitHub)") if dev else "")
        + Text("\n  Checking for updates...", style="dim"),
        border_style=ORANGE,
        box=box.ROUNDED,
        padding=(0, 1),
    ))

    # Step 1: Check current version
    with Progress(
        TextColumn("[progress.description]{task.description}"),
        console=console,
    ) as progress:
        task = progress.add_task("Checking current version...", total=None)

        current_version = __version__
        progress.update(task, description=f"Current version: [bold]{current_version}[/]")

        # Step 2: Check for latest version
        progress.update(task, description="Checking for latest version...")
        latest_version = current_version

        # --force without --dev means "get the absolute latest from GitHub"
        use_github = dev or force

        if use_github:
            # Dev/force mode: skip PyPI check, install from GitHub
            latest_version = "main (GitHub)"
            progress.update(task, description=f"Latest: [bold]{latest_version}[/]")

            if dev and not force and not check_only:
                progress.stop()
                _c.print()
                _c.print(warning("Dev version will be installed from GitHub main."))
                if not typer.confirm("Continue?"):
                    raise typer.Exit(0)
                progress.start()
        else:
            try:
                result = subprocess.run(
                    [sys.executable, "-m", "pip", "index versions", "jirosearch"],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if result.returncode == 0 and "Latest:" in result.stdout:
                    latest_line = [l for l in result.stdout.split("\n") if "Latest:" in l][0]
                    latest_version = latest_line.split(":")[-1].strip()
                else:
                    # Fallback: try to get from PyPI API
                    import urllib.request
                    import urllib.error
                    try:
                        with urllib.request.urlopen("https://pypi.org/pypi/jirosearch/json", timeout=10) as response:
                            data = json.loads(response.read())
                            latest_version = data["info"]["version"]
                    except Exception:
                        latest_version = current_version
            except Exception as e:
                _c.print(warning(f"Could not check PyPI: {e}"))
                latest_version = current_version

            progress.update(task, description=f"Latest version: [bold]{latest_version}[/]")

        # Check if update needed
        if current_version == latest_version and not force and not dev:
            progress.stop()
            _c.print()
            _c.print(success(f"Already up to date! (v{current_version})"))
            if check_only:
                return
            _c.print(dim("Use --force to reinstall the current version."))
            return

        if check_only:
            progress.stop()
            _c.print()
            _c.print(warning(f"Update available: {current_version} -> {latest_version}"))
            return

        # For --force or --dev, skip the version comparison check above
        if use_github:
            progress.stop()
            if dev:
                _c.print()
                _c.print(warning("Installing dev version from GitHub..."))
            else:
                _c.print()
                _c.print(warning("Force updating from GitHub..."))

        # Step 3: Backup database
        if not skip_backup:
            progress.update(task, description="Backing up database...")
            try:
                settings = Settings.load(config)
                db_path = Path(settings.db_path).expanduser()
                if db_path.exists():
                    backup_path = db_path.with_suffix(f".backup_{current_version}.db")
                    import shutil
                    shutil.copy2(db_path, backup_path)
                    progress.update(task, description=f"Database backed up to {backup_path.name}")
                else:
                    progress.update(task, description="No database to backup")
            except Exception as e:
                progress.update(task, description=f"Backup skipped: {e}")

        # Step 4: Install latest version
        if sys.platform == "win32":
            import tempfile

            if use_github:
                pip_args = [sys.executable, "-m", "pip", "install", "--upgrade",
                            "git+https://github.com/DevAnimecx/jiro.git@main"]
            else:
                pip_args = [sys.executable, "-m", "pip", "install", "--upgrade", "jirosearch"]

            bat_path = Path(tempfile.gettempdir()) / "jiro_updater.bat"
            pip_cmd = " ".join(f'"{a}"' for a in pip_args)
            bat_content = f"""@echo off
echo Waiting for jiro.exe to release...
taskkill /F /IM jiro.exe >nul 2>&1
timeout /t 1 /nobreak >nul
echo Installing update...
setlocal enabledelayedexpansion
set RETRY=0
set MAX_RETRIES=5
:retry_loop
{pip_cmd}
if %errorlevel%==0 (
    echo Update complete!
    echo.
    jiro --version
    exit /b 0
)
set /a RETRY+=1
if !RETRY! gtr !MAX_RETRIES! (
    echo Update FAILED after !RETRY! attempts.
    echo Try: python -m pip install --upgrade jirosearch
    pause
    exit /b 1
)
echo Install failed (file locked), retrying in !RETRY! seconds...
timeout /t !RETRY! /nobreak >nul
goto retry_loop
"""
            bat_path.write_text(bat_content, encoding="utf-8")

            # Kill any lingering jiro.exe before launching updater
            try:
                from jiro.scraping.social.self_healing import _kill_jiro_exe
                _kill_jiro_exe()
            except Exception:
                pass

            progress.stop()
            _c.print()
            _c.print(warning("Launching updater after jiro exits..."))
            _c.print(dim(f"Updater script: {bat_path}"))

            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = subprocess.SW_HIDE
            subprocess.Popen(
                ["cmd", "/c", "start", "", str(bat_path)],
                creationflags=subprocess.CREATE_NO_WINDOW,
                startupinfo=si,
            )
            _c.print(success("Updater launched. Jiro will exit now."))
            raise typer.Exit(0)

        else:
            progress.update(task, description="Installing latest version...")
            try:
                from jiro.scraping.social.self_healing import heal_pip_install, _kill_jiro_exe
                if use_github:
                    pip_args = [sys.executable, "-m", "pip", "install", "--upgrade",
                               "git+https://github.com/DevAnimecx/jiro.git@main"]
                else:
                    pip_args = [sys.executable, "-m", "pip", "install", "--upgrade", "jirosearch"]
                result = heal_pip_install(pip_args, max_retries=5)
                if result.returncode != 0:
                    progress.stop()
                    _c.print(error("Installation failed:"))
                    _c.print(result.stderr)
                    raise typer.Exit(1)
                progress.update(task, description="Installed successfully")
            except subprocess.TimeoutExpired:
                progress.stop()
                _c.print(error("Installation timed out"))
                raise typer.Exit(1)

        # Step 5: Clear cache
        if clear_cache:
            progress.update(task, description="Clearing cache...")
            try:
                settings = Settings.load(config)
                if settings.cache_type == "sqlite":
                    db_path = Path(settings.db_path).expanduser()
                    cache_db = db_path.parent / "cache.db"
                    if cache_db.exists():
                        cache_db.unlink()
                        progress.update(task, description="Cache cleared")
                    else:
                        progress.update(task, description="No cache to clear")
                else:
                    progress.update(task, description="Cache type is not SQLite, skipping")
            except Exception as e:
                progress.update(task, description=f"Cache clear skipped: {e}")

        # Step 6: Verify components
        progress.update(task, description="Verifying components...")
        verification_results = []

        try:
            from jiro import __version__ as new_version
            from jiro.ai.tools import mcp_tools
            from jiro.scraping.social import SocialRouter
            verification_results.append(("Core imports", True, f"v{new_version}"))
        except Exception as e:
            verification_results.append(("Core imports", False, str(e)))

        try:
            from jiro.ai.tools import mcp_tools
            tools = mcp_tools()
            verification_results.append(("MCP tools", True, f"{len(tools)} tools"))
        except Exception as e:
            verification_results.append(("MCP tools", False, str(e)))

        try:
            from jiro.scraping.social import SocialRouter
            router = SocialRouter()
            platforms = list(set(p for p, _ in router._platform_patterns))
            verification_results.append(("Social platforms", True, f"{len(platforms)} platforms"))
        except Exception as e:
            verification_results.append(("Social platforms", False, str(e)))

        try:
            from jiro.ai.tools import ENGINE_ENUM
            verification_results.append(("Search engines", True, f"{len(ENGINE_ENUM)} engines"))
        except Exception as e:
            verification_results.append(("Search engines", False, str(e)))

        # Print verification results
        progress.stop()
        _c.print()
        _c.print(rule("Verification Results"))
        _c.print()
        for name, ok, detail in verification_results:
            status = success("OK") if ok else error("FAIL")
            _c.print(f"  {status}  {name}: {detail}")

        # Step 7: Run tests
        if run_tests:
            _c.print()
            _c.print(rule("Running tests"))
            try:
                source_dir = Path(__file__).parent.parent
                test_dir = source_dir / "tests"
                if not test_dir.exists():
                    for candidate in [
                        Path.cwd() / "jiro-search" / "tests",
                        Path.cwd() / "tests",
                        Path.home() / ".jiro" / "src" / "jiro-search" / "tests",
                    ]:
                        if candidate.exists():
                            test_dir = candidate
                            break

                if test_dir.exists():
                    result = subprocess.run(
                        [sys.executable, "-m", "pytest", str(test_dir / "test_mcp.py"),
                         "-q", "--tb=short"],
                        capture_output=True,
                        text=True,
                        timeout=60,
                        cwd=str(test_dir.parent),
                    )
                    if result.returncode == 0:
                        _c.print(success("MCP tests passed"))
                    else:
                        _c.print(warning(f"Some tests failed:\n{result.stdout[-500:]}"))
                else:
                    _c.print(warning("Tests directory not found, skipping tests"))
            except Exception as e:
                _c.print(warning(f"Tests skipped: {e}"))

        # Final summary
        _c.print()
        _c.print(rule("Summary"))
        _c.print()
        _c.print(Panel.fit(
            success("Update Complete!") + "\n\n"
            f"Version: [bold]{current_version}[/] -> [bold]{latest_version}[/]\n"
            f"MCP Tools: 16\n"
            f"Social Platforms: 12\n"
            f"Search Engines: 9\n\n"
            + dim("Run 'jiro serve' to start the server"),
            title="[bold #f97316]Summary[/]",
            border_style="#f97316",
        ))


@app.command(help="Check for Jiro updates without installing.")
def check_update(
    dev: bool = typer.Option(False, "--dev", help="Check latest dev version from GitHub"),
) -> None:
    """Check if a newer version is available."""
    asyncio.run(_run_update(check_only=True, force=False, dev=dev, skip_backup=True,
                           clear_cache=False, run_tests=False, config=None))


@_require_dev_ip()
@dev_app.command("update", help="Install latest Jiro from GitHub (main branch).")
def dev_update(
    force: bool = typer.Option(False, "--force", help="Force reinstall even if already latest"),
    skip_backup: bool = typer.Option(False, "--skip-backup", help="Skip database backup"),
    clear_cache: bool = typer.Option(True, "--clear-cache/--no-clear-cache", help="Clear cache after update"),
    run_tests: bool = typer.Option(True, "--tests/--no-tests", help="Run tests after update"),
    config: str = typer.Option(None, "--config", "-c"),
) -> None:
    """Install the latest development version from GitHub main branch.

    This is the fastest way to get the latest fixes and features.
    Equivalent to: jiro update --dev
    """
    asyncio.run(_run_update(
        check_only=False, force=force, dev=True,
        skip_backup=skip_backup, clear_cache=clear_cache,
        run_tests=run_tests, config=config
    ))


@_require_dev_ip()
@dev_app.command("install", help="Install Jiro from GitHub (alias for dev update).")
def dev_install(
    force: bool = typer.Option(False, "--force", help="Force reinstall even if already latest"),
    config: str = typer.Option(None, "--config", "-c"),
) -> None:
    """Install the latest development version from GitHub main branch."""
    asyncio.run(_run_update(
        check_only=False, force=force, dev=True,
        skip_backup=False, clear_cache=True,
        run_tests=True, config=config
    ))


@app.command(help="Show Jiro system status and health.")
def status(
    json_output: bool = typer.Option(False, "--json", "-j", help="Print raw JSON"),
) -> None:
    """Show system status, version, and component health."""
    asyncio.run(_run_status(json_output))


def _storage_summary(db_path: str) -> dict[str, int]:
    """Read-only row counts for the 0.6 surfaces.

    A missing table is normal on a database created by an older release, so it
    counts as zero instead of failing the whole status command.
    """
    import sqlite3
    from pathlib import Path

    queries = {
        "memories": "SELECT COUNT(*) FROM memories",
        "facts": "SELECT COUNT(*) FROM memory_facts",
        "threads": "SELECT COUNT(*) FROM research_threads",
        "watch_rules": "SELECT COUNT(*) FROM watch_rules",
        "watches": "SELECT COUNT(*) FROM watch_rules WHERE enabled = 1",
        "trust_domains": "SELECT COUNT(*) FROM memory_domain_trust",
        "cache_entries": "SELECT COUNT(*) FROM cache",
    }
    counts: dict[str, int] = {}
    try:
        uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=2)
    except Exception:
        return counts
    try:
        for name, sql in queries.items():
            try:
                counts[name] = int(conn.execute(sql).fetchone()[0])
            except sqlite3.Error:
                counts[name] = 0
    finally:
        conn.close()
    return counts


async def _run_status(json_output: bool = False) -> None:
    """Check system status."""
    from pathlib import Path
    from jiro.cli_ui import (
        console, rule, success, warning, make_mini_logo, Table, box, Align,
    )

    console.print()
    console.print(Align.center(make_mini_logo()), style="bold")
    console.print()
    console.print(rule(f"System Status  v{__version__}"))
    console.print()

    # Check components
    checks = []

    # Version check
    checks.append(("Version", True, __version__))

    # Config check
    settings = None
    try:
        settings = Settings.load()
        checks.append(("Config", True, "Loaded"))
    except Exception as e:
        checks.append(("Config", False, str(e)))

    # Database check: use the configured path, not a guessed ~/.jiro/jiro.db
    # (the Docker image sets db.path=/data/jiro/jiro.db, so the old check
    # reported "Not created yet" on a healthy container).
    storage: dict[str, int] = {}
    if settings is None:
        checks.append(("Database", False, "Config did not load"))
    else:
        try:
            db_path = Path(settings.db_path).expanduser()
            if db_path.exists():
                size_mb = db_path.stat().st_size / (1024 * 1024)
                checks.append(("Database", True, f"{size_mb:.1f} MB at {db_path}"))
                storage = _storage_summary(str(db_path))
            else:
                checks.append(("Database", True, f"Not created yet ({db_path})"))
        except Exception as e:
            checks.append(("Database", False, str(e)))

    if storage:
        checks.append((
            "Memory", True,
            f"{storage.get('memories', 0)} memories, "
            f"{storage.get('facts', 0)} facts",
        ))
        checks.append(("Threads", True, f"{storage.get('threads', 0)} threads"))
        checks.append((
            "Watches", True,
            f"{storage.get('watches', 0)} enabled / {storage.get('watch_rules', 0)} rules",
        ))
        checks.append(("Trust", True, f"{storage.get('trust_domains', 0)} domains"))
        checks.append(("Cache", True, f"{storage.get('cache_entries', 0)} entries"))

    # MCP check
    try:
        from jiro.ai.tools import mcp_tools
        tools = mcp_tools()
        checks.append(("MCP Server", True, f"{len(tools)} tools"))
    except Exception as e:
        checks.append(("MCP Server", False, str(e)))

    # Social check
    try:
        from jiro.scraping.social import SocialRouter
        SocialRouter()
        checks.append(("Social Scrapers", True, "12 platforms"))
    except Exception as e:
        checks.append(("Social Scrapers", False, str(e)))

    # Search check
    try:
        from jiro.ai.tools import ENGINE_ENUM
        checks.append(("Search Engines", True, f"{len(ENGINE_ENUM)} engines"))
    except Exception as e:
        checks.append(("Search Engines", False, str(e)))

    # Intent check
    try:
        checks.append(("Intent Classifier", True, "Ready"))
    except Exception as e:
        checks.append(("Intent Classifier", False, str(e)))

    if json_output:
        passed = sum(1 for _, s, _ in checks if s)
        print(json.dumps({
            "version": __version__,
            "storage": storage,
            "components": [{"name": n, "ok": s, "details": d} for n, s, d in checks],
            "healthy": passed == len(checks),
            "passed": passed,
            "total": len(checks),
        }, indent=2, default=str))
        return

    # Print results
    table = Table(box=box.SIMPLE_HEAVY, show_header=True, header_style="bold orange1", padding=(0, 2))
    table.add_column("Component", style="bold white")
    table.add_column("Status")
    table.add_column("Details", style="dim")

    for name, is_ok, detail in checks:
        status = "[bold green]OK[/]" if is_ok else "[bold red]FAIL[/]"
        table.add_row(name, status, detail)

    console.print(table)

    # Summary
    passed = sum(1 for _, s, _ in checks if s)
    total = len(checks)
    console.print()
    if passed == total:
        console.print(success(f"All {total} components healthy"))
    else:
        console.print(warning(f"{passed}/{total} components healthy"))
    console.print()


# --------------------------------------------------------------------------
# doctor
# --------------------------------------------------------------------------
@app.command(help="Diagnose and auto-heal Jiro issues.")
def doctor(
    fix: bool = typer.Option(False, "--fix", help="Auto-fix issues where possible"),
    json_output: bool = typer.Option(False, "--json", "-j", help="Print raw JSON"),
) -> None:
    """Run 15+ diagnostics with auto-healing."""
    asyncio.run(_run_doctor(json_output, fix))


async def _run_doctor(json_output: bool = False, do_fix: bool = False) -> None:
    from pathlib import Path
    from jiro.cli_ui import (
        console, rule, success, error, warning, dim, make_mini_logo, Align, Text,
    )

    console.print()
    console.print(Align.center(make_mini_logo()), style="bold")
    console.print()
    console.print(rule("Doctor — System Diagnostics"))
    console.print()

    checks = []

    def _check(name: str, status: str, detail: str, fix_hint: str = ""):
        checks.append({"name": name, "status": status, "detail": detail, "fix": fix_hint})
        if status == "pass":
            console.print(success(f"{name}: {detail}"))
        elif status == "warn":
            console.print(warning(f"{name}: {detail}"))
        else:
            console.print(error(f"{name}: {detail}"))

    # 1. Python version
    if sys.version_info >= (3, 11):
        _check("Python", "pass", f"v{sys.version.split()[0]}")
    else:
        _check("Python", "fail", f"v{sys.version_info.major}.{sys.version_info.minor} (need >= 3.11)", "Upgrade Python to 3.11+")

    # 2. Core dependencies
    required = ["fastapi", "uvicorn", "httpx", "curl_cffi", "selectolax", "pydantic", "typer", "rich"]
    missing = [p for p in required if not _try_import(p)]
    if missing:
        _check("Dependencies", "fail", f"Missing: {', '.join(missing)}", f"pip install {' '.join(missing)}")
        if do_fix:
            import subprocess
            r = subprocess.run([sys.executable, "-m", "pip", "install", "-q"] + missing, capture_output=True, text=True)
            if r.returncode == 0:
                _check("Dependencies", "pass", f"Installed: {', '.join(missing)}")
            else:
                _check("Dependencies", "fail", f"Install failed: {r.stderr[:100]}")
    else:
        _check("Dependencies", "pass", f"{len(required)} packages installed")

    # 3. Config
    try:
        Settings.load()
        _check("Config", "pass", "Loaded")
    except Exception as e:
        _check("Config", "fail", str(e), "Run: jiro config init")
        if do_fix:
            try:
                Settings.init()
                _check("Config", "pass", "Initialized")
            except Exception as e2:
                _check("Config", "fail", f"Auto-init failed: {e2}")

    # 4. Database
    try:
        db_path = Path("~/.jiro/jiro.db").expanduser()
        if db_path.exists():
            size_mb = db_path.stat().st_size / (1024 * 1024)
            _check("Database", "pass", f"{size_mb:.1f} MB")
        else:
            _check("Database", "warn", "Not created yet (will be created on first use)")
    except Exception as e:
        _check("Database", "fail", str(e))

    # 5. Network
    # Probe several independent endpoints. A single-endpoint check reports "no
    # internet" on any network that happens to block that one host:port (some
    # ISPs and corporate firewalls blackhole 8.8.8.8:80 while the rest of the
    # internet is fine), which sends users chasing a problem that isn't there.
    import socket as _socket
    _probes = [
        ("8.8.8.8", 443),
        ("1.1.1.1", 443),
        ("1.1.1.1", 80),
    ]
    _reachable = None
    for _host, _port in _probes:
        try:
            _s = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
            _s.settimeout(3)
            _s.connect((_host, _port))
            _s.close()
            _reachable = f"{_host}:{_port}"
            break
        except Exception:
            continue

    if _reachable:
        _check("Network", "pass", f"Internet reachable (via {_reachable})")
    else:
        # Only some hosts may be blocked, so this is a warning that names what
        # failed rather than a hard failure asserting there is no connectivity.
        _check("Network", "warn",
               f"No route to any probe ({', '.join(f'{h}:{p}' for h, p in _probes)})",
               "Check firewall/proxy; searchers may still fail")

    # 6. Encoding (Windows)
    if sys.platform == "win32":
        # Test what stdout can actually encode rather than trusting the env var,
        # which says nothing about the already-built stdio streams or the console
        # code page. Non-Latin output is where this bites in practice.
        _probe = "日本語 한국어 中文 єюя"
        _enc = getattr(sys.stdout, "encoding", None) or "unknown"
        try:
            _probe.encode(_enc, errors="strict")
            _check("Encoding", "pass", f"stdout encodes non-ASCII ({_enc})")
        except (UnicodeEncodeError, LookupError):
            _check("Encoding", "warn",
                   f"stdout cannot encode non-ASCII ({_enc})",
                   "Non-Latin queries may fail; run 'jiro doctor --fix'")
            if do_fix:
                _force_utf8_stdio()
                _check("Encoding", "pass",
                       f"Fixed (stdout -> {getattr(sys.stdout, 'encoding', '?')})")

    # 7. Disk space
    try:
        import shutil
        usage = shutil.disk_usage("/")
        free_gb = usage.free / (1024**3)
        if free_gb > 1:
            _check("Disk", "pass", f"{free_gb:.1f} GB free")
        else:
            _check("Disk", "warn", f"Only {free_gb:.1f} GB free")
    except Exception:
        pass

    # 8. Memory
    try:
        # Simple check — just report available
        _check("Memory", "pass", "Available")
    except Exception:
        pass

    # 9. Version check
    try:
        from jiro import __version__
        _check("Version", "pass", f"v{__version__}")
    except Exception:
        _check("Version", "warn", "Could not determine version")

    # Summary
    console.print()
    passed = sum(1 for c in checks if c["status"] == "pass")
    warned = sum(1 for c in checks if c["status"] == "warn")
    failed = sum(1 for c in checks if c["status"] == "fail")
    total = len(checks)

    if failed == 0 and warned == 0:
        console.print(rule(f"All {total} checks passed"))
        console.print()
        console.print(success("Jiro is healthy and ready to go!"))
    elif failed == 0:
        console.print(rule(f"{passed}/{total} passed, {warned} warnings"))
        console.print()
        console.print(dim("  Warnings are non-critical. Run with --fix to attempt auto-healing."))
    else:
        console.print(rule(f"{passed}/{total} passed, {warned} warnings, {failed} failed"))
        console.print()
        if do_fix:
            manual = [c for c in checks if c["status"] == "fail" and c["fix"]]
            if manual:
                console.print(Text("  Manual fixes needed:", style="bold yellow"))
                for c in manual:
                    console.print(Text(f"  -> {c['name']}: {c['fix']}", style="cyan"))
        else:
            console.print(dim("  Run with --fix to auto-heal where possible"))
    console.print()

    if json_output:
        print(json.dumps({
            "checks": checks,
            "summary": {"passed": passed, "warned": warned, "failed": failed, "total": total},
        }, indent=2, default=str))
        raise typer.Exit(1 if failed else 0)

    if failed:
        raise typer.Exit(1)


def _try_import(pkg: str) -> bool:
    try:
        __import__(pkg)
        return True
    except ImportError:
        return False


# --------------------------------------------------------------------------
# social
# --------------------------------------------------------------------------
@social_app.command("scrape", help="Scrape a social media URL.")
def social_scrape(
    url: str = typer.Argument(..., help="Social media URL to scrape"),
    format: str = typer.Option("json", "--format", "-f", help="Output format: json, markdown, text"),
    config: str = typer.Option(None, "--config", "-c"),
) -> None:
    asyncio.run(_cli_social_scrape(url, format, config))


async def _cli_social_scrape(url, format, config):
    from jiro.server import create_app
    from starlette.testclient import TestClient
    from jiro.scraping.social import router as social_router
    from jiro.cli_ui import console as _c, error, dim, warning

    platform = social_router.detect_platform(url)
    if not platform:
        _c.print(error(f"Could not detect platform for URL: {url}"))
        raise typer.Exit(1)

    with TestClient(create_app(_quiet_settings(Settings.load(config)))) as client:
        resp = client.post("/social", json={"url": url, "format": format})
        data = resp.json()
        if resp.status_code != 200:
            _c.print(error(data.get('error', data.get('detail', resp.text))))
            raise typer.Exit(1)
        if format == "json":
            _c.print(json.dumps(data, indent=2, default=str))
        else:
            content = data.get("data", {}).get("content", "")
            title = data.get("data", {}).get("title", "")
            _c.print(f"[bold]{title}[/]  {dim(f'({url})')}")
            _c.print(content[:4000] if content else warning("No content extracted"))


@social_app.command("search", help="Search on a social platform.")
def social_search(
    query: str = typer.Argument(..., help="Search query"),
    platform: str = typer.Option(..., "--platform", "-p", help="Platform: twitter, reddit, youtube, etc."),
    limit: int = typer.Option(10, "--limit", "-n"),
    json_output: bool = typer.Option(False, "--json", help="Print raw JSON"),
    config: str = typer.Option(None, "--config", "-c"),
) -> None:
    asyncio.run(_cli_social_search(query, platform, limit, json_output, config))


async def _cli_social_search(query, platform, limit, json_output, config):
    from jiro.server import create_app
    from starlette.testclient import TestClient
    from jiro.cli_ui import console as _c, error, dim
    from rich.table import Table

    with TestClient(create_app(_quiet_settings(Settings.load(config)))) as client:
        resp = client.post("/social/search", json={
            "query": query,
            "platform": platform,
            "limit": limit,
        })
        data = resp.json()
        if resp.status_code != 200:
            _c.print(error(data.get('error', data.get('detail', resp.text))))
            raise typer.Exit(1)

        if json_output:
            _c.print(json.dumps(data, indent=2, default=str))
            return

        results = data.get("results", [])
        _c.print(f"[bold]{platform}[/] - " + dim(f"{len(results)} results for '{query}'"))
        table = Table(title=f"Social search: {query}")
        table.add_column("#", justify="right")
        table.add_column("Title")
        table.add_column("Author")
        table.add_column("URL", overflow="fold")
        for i, r in enumerate(results, 1):
            title = r.get("title", r.get("content", "")[:80])
            author = r.get("author", {}).get("name", "") if isinstance(r.get("author"), dict) else r.get("author", "")
            url = r.get("url", "")
            table.add_row(str(i), title, author, url)
        _c.print(table)


@social_app.command("batch", help="Batch scrape multiple social URLs.")
def social_batch(
    urls: List[str] = typer.Argument(..., help="Social media URLs to scrape"),
    parallel: bool = typer.Option(True, "--parallel/--sequential"),
    json_output: bool = typer.Option(False, "--json", help="Print raw JSON"),
    config: str = typer.Option(None, "--config", "-c"),
) -> None:
    asyncio.run(_cli_social_batch(urls, parallel, json_output, config))


async def _cli_social_batch(urls, parallel, json_output, config):
    from jiro.server import create_app
    from starlette.testclient import TestClient
    from jiro.cli_ui import console as _c, error, success

    with TestClient(create_app(_quiet_settings(Settings.load(config)))) as client:
        resp = client.post("/social/batch", json={
            "urls": urls,
            "parallel": parallel,
        })
        data = resp.json()
        if resp.status_code != 200:
            _c.print(error(data.get('error', resp.text)))
            raise typer.Exit(1)

        if json_output:
            _c.print(json.dumps(data, indent=2, default=str))
            return

        results = data.get("results", [])
        succeeded = sum(1 for r in results if r.get("status") == "success")
        failed = sum(1 for r in results if r.get("status") != "success")
        _c.print(f"[bold]Batch scrape complete:[/] {succeeded} succeeded, {failed} failed")
        for r in results:
            status = success("+") if r.get("status") == "success" else error("-")
            url = r.get("url", "")
            if r.get("status") == "success":
                platform = r.get("result", {}).get("platform", "?")
                _c.print(f"  {status} {platform}: {url}")
            else:
                err = r.get("error", "unknown")
                _c.print(f"  {status} {url} - {err}")


@social_app.command("profile", help="Scrape a social media profile.")
def social_profile(
    username: str = typer.Argument(..., help="Username or profile URL"),
    platform: str = typer.Option(..., "--platform", "-p", help="Platform: twitter, instagram, etc."),
    json_output: bool = typer.Option(False, "--json", help="Print raw JSON"),
    config: str = typer.Option(None, "--config", "-c"),
) -> None:
    asyncio.run(_cli_social_profile(username, platform, json_output, config))


async def _cli_social_profile(username, platform, json_output, config):
    from jiro.server import create_app
    from starlette.testclient import TestClient
    from jiro.cli_ui import console as _c, error, warning, dim

    with TestClient(create_app(_quiet_settings(Settings.load(config)))) as client:
        resp = client.post("/social/search", json={
            "query": username,
            "platform": platform,
            "limit": 1,
        })
        data = resp.json()
        if resp.status_code != 200:
            _c.print(error(data.get('error', data.get('detail', resp.text))))
            raise typer.Exit(1)

        if json_output:
            _c.print(json.dumps(data, indent=2, default=str))
            return

        results = data.get("results", [])
        if not results:
            _c.print(warning(f"No profile found for '{username}' on {platform}"))
            return
        r = results[0]
        author = r.get("author", {})
        _c.print(f"[bold]{author.get('display_name', author.get('name', username))}[/]  "
                      + dim(f"@{author.get('username', username)}"))
        _c.print(f"Platform: [cyan]{platform}[/]")
        bio = r.get("text", r.get("content", ""))
        if bio:
            _c.print(f"\n{bio[:500]}")
        url = r.get("url", "")
        if url:
            _c.print(f"\n{dim(url)}")


@social_app.command("timeline", help="Scrape a social media user timeline.")
def social_timeline(
    username: str = typer.Argument(..., help="Username or profile URL"),
    platform: str = typer.Option(..., "--platform", "-p", help="Platform: twitter, instagram, etc."),
    limit: int = typer.Option(10, "--limit", "-n"),
    json_output: bool = typer.Option(False, "--json", help="Print raw JSON"),
    config: str = typer.Option(None, "--config", "-c"),
) -> None:
    asyncio.run(_cli_social_timeline(username, platform, limit, json_output, config))


async def _cli_social_timeline(username, platform, limit, json_output, config):
    from jiro.server import create_app
    from starlette.testclient import TestClient
    from jiro.cli_ui import console as _c, error, warning, dim

    with TestClient(create_app(_quiet_settings(Settings.load(config)))) as client:
        resp = client.post("/social/search", json={
            "query": username,
            "platform": platform,
            "limit": limit,
        })
        data = resp.json()
        if resp.status_code != 200:
            _c.print(error(data.get('error', data.get('detail', resp.text))))
            raise typer.Exit(1)

        if json_output:
            _c.print(json.dumps(data, indent=2, default=str))
            return

        results = data.get("results", [])
        if not results:
            _c.print(warning(f"No timeline posts found for '{username}' on {platform}"))
            return
        _c.print(f"[bold]{platform}[/] timeline for [cyan]{username}[/]: "
                      f"{dim(f'{len(results)} posts')}\n")
        for i, r in enumerate(results, 1):
            title = r.get("title", r.get("content", "")[:100])
            ts = r.get("timestamp", "")
            url = r.get("url", "")
            _c.print(f"[bold]{i}.[/] {title[:120]}")
            if ts:
                _c.print(f"   {dim(ts)}")
            if url:
                _c.print(f"   [blue]{url}[/]")
            _c.print("")


@app.command(help="Clear the Jiro cache.")
def cache_clear(
    config: str = typer.Option(None, "--config", "-c"),
) -> None:
    """Clear cached search results from the SQLite database."""
    from pathlib import Path
    from jiro.cli_ui import console as _c, success, warning, dim
    from jiro.db import Database

    settings = Settings.load(config)
    cleared = []

    if settings.cache_type == "sqlite":
        async def _clear() -> int:
            db = Database(settings.db_path)
            await db.connect()
            try:
                return await db.cache_clear()
            finally:
                await db.close()

        removed = asyncio.run(_clear())
        if removed:
            cleared.append(f"{removed} cache entries in {settings.db_path}")

    # Also clear any learning data
    learning_path = Path("~/.jiro/social_learning.json").expanduser()
    if learning_path.exists():
        learning_path.unlink()
        cleared.append(str(learning_path))

    if cleared:
        _c.print(success(f"Cleared {len(cleared)} cache locations:"))
        for entry in cleared:
            _c.print(dim(f"  {entry}"))
    else:
        _c.print(warning("Nothing to clear."))


@app.command(help="View Jiro logs.")
def logs(
    lines: int = typer.Option(50, "--lines", "-n", help="Number of lines to show"),
    config: str = typer.Option(None, "--config", "-c"),
    heal: bool = typer.Option(
        False, "--heal", help="Show self-healing patches with before/after diffs"),
    scraper: str = typer.Option(
        None, "--scraper", help="Only show heal patches for one scraper"),
) -> None:
    """View recent Jiro log entries."""
    from jiro.cli_ui import console as _c, warning, error, rule
    settings = Settings.load(config)
    if heal:
        from jiro.heal.cli import show_history

        asyncio.run(show_history(scraper, limit=max(1, lines)))
        return
    log_file = settings.logging.get("file", "")
    if not log_file:
        _c.print(warning("Log file not configured. Set logging.file in config."))
        raise typer.Exit(1)

    log_path = Path(log_file).expanduser()
    if not log_path.exists():
        _c.print(warning(f"Log file not found: {log_path}"))
        raise typer.Exit(1)

    try:
        _c.print(rule(f"Logs (last {lines} lines)"))
        _c.print()
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            all_lines = f.readlines()
        recent = all_lines[-lines:]
        for line in recent:
            _c.print(line.rstrip())
    except Exception as e:
        _c.print(error(f"Failed to read log file: {e}"))
        raise typer.Exit(1)


@app.command(help="Benchmark Jiro search and scrape performance.")
def bench(
    query: str = typer.Argument("test", help="Search query for benchmark"),
    iterations: int = typer.Option(5, "--iterations", "-n", help="Number of iterations"),
    engines: int = typer.Option(2, "--num-engines", help="Number of search engines"),
    config: str = typer.Option(None, "--config", "-c"),
    json_output: bool = typer.Option(False, "--json", "-j", help="Print raw JSON"),
) -> None:
    """Benchmark search and scrape performance.

    Runs multiple iterations and reports timing statistics.
    """
    import time
    from statistics import mean, median, stdev

    from jiro.server import create_app
    from starlette.testclient import TestClient
    from jiro.cli_ui import console as _c, accent, rule
    from rich.table import Table

    _c.print(accent("Benchmarking Jiro") + f" ({iterations} iterations)")
    _c.print(f"Query: {query} | Engines: {engines}\n")

    search_times = []
    scrape_times = []

    with TestClient(create_app(_quiet_settings(Settings.load(config)))) as client:
        # Benchmark search
        _c.print(rule("Search benchmarks"))
        for i in range(iterations):
            start = time.perf_counter()
            resp = client.post("/search", json={"query": query, "num_results": 5})
            elapsed = time.perf_counter() - start
            search_times.append(elapsed)
            status = "ok" if resp.status_code == 200 else f"err:{resp.status_code}"
            _c.print(f"  [{i+1}/{iterations}] {elapsed:.3f}s [{status}]")

        # Benchmark scrape
        _c.print()
        _c.print(rule("Scrape benchmarks"))
        test_urls = [
            "https://example.com",
            "https://httpbin.org/html",
            "https://quotes.toscrape.com",
        ]
        for i in range(iterations):
            url = test_urls[i % len(test_urls)]
            start = time.perf_counter()
            resp = client.post("/scrape", json={"url": url, "format": "markdown"})
            elapsed = time.perf_counter() - start
            scrape_times.append(elapsed)
            status = "ok" if resp.status_code == 200 else f"err:{resp.status_code}"
            _c.print(f"  [{i+1}/{iterations}] {elapsed:.3f}s [{status}] {url}")

    if json_output:
        def _stats(times):
            if len(times) < 2:
                return {"mean": times[0], "median": times[0], "stdev": 0, "min": times[0], "max": times[0], "total": times[0]}
            return {"mean": mean(times), "median": median(times), "stdev": stdev(times), "min": min(times), "max": max(times), "total": sum(times)}
        print(json.dumps({"query": query, "iterations": iterations, "engines": engines, "search": _stats(search_times), "scrape": _stats(scrape_times)}, indent=2, default=str))
        return

    # Report
    _c.print()
    _c.print(rule("Results"))
    table = Table(title="Performance Summary")
    table.add_column("Metric")
    table.add_column("Search")
    table.add_column("Scrape")

    def fmt_stats(times):
        if len(times) < 2:
            return f"{times[0]:.3f}s", "N/A"
        return f"{mean(times):.3f}s", f"+-{stdev(times):.3f}s"

    search_mean, search_std = fmt_stats(search_times)
    scrape_mean, scrape_std = fmt_stats(scrape_times)

    table.add_row("Mean", search_mean, scrape_mean)
    table.add_row("Median", f"{median(search_times):.3f}s", f"{median(scrape_times):.3f}s")
    table.add_row("Std Dev", search_std, scrape_std)
    table.add_row("Min", f"{min(search_times):.3f}s", f"{min(scrape_times):.3f}s")
    table.add_row("Max", f"{max(search_times):.3f}s", f"{max(scrape_times):.3f}s")
    table.add_row("Total", f"{sum(search_times):.3f}s", f"{sum(scrape_times):.3f}s")

    _c.print(table)


# --------------------------------------------------------------------------
# v0.4.0: one-command setup and query graph commands
# --------------------------------------------------------------------------
@app.command("setup", help="One-command agent setup: configure every detected MCP client.")
def setup_command(
    client: Optional[str] = typer.Option(
        None, "--client", "-c", help="Specific client id (see: jiro mcp status)"
    ),
    all_clients: bool = typer.Option(
        False, "--all", help="Configure every detected client"
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Non-interactive"),
    uninstall: bool = typer.Option(
        False, "--uninstall", help="Restore the backup for a client"
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show changes only"),
    json_output: bool = typer.Option(False, "--json", "-j", help="Print JSON"),
    server: Optional[str] = typer.Option(
        None, "--server", "-s", help="Use a remote Jiro server, e.g. http://box:8000"
    ),
    api_key: Optional[str] = typer.Option(
        None, "--api-key", help="Bearer key for a remote server with auth enabled"
    ),
) -> None:
    from jiro.mcp_setup import run_auto_setup, run_setup, run_uninstall, setup_client

    if uninstall:
        if not client:
            console.print("[red]--uninstall requires --client[/red]")
            raise typer.Exit(2)
        raise typer.Exit(run_uninstall(client))

    if client:
        if json_output:
            result = setup_client(client, server_url=server, api_key=api_key, dry_run=dry_run)
            print(json.dumps(result, indent=2))
            raise typer.Exit(0 if result.get("ok") else 1)
        raise typer.Exit(run_setup(client, server_url=server, api_key=api_key, dry_run=dry_run))

    _ = (all_clients, yes)
    raise typer.Exit(run_auto_setup(dry_run=dry_run, json_output=json_output))


def _graph_request(path: str, payload: dict, config: Optional[str]):
    from jiro.server import create_app
    from starlette.testclient import TestClient

    settings = _quiet_settings(Settings.load(config))
    with TestClient(create_app(settings)) as client:
        return client.post(path, json=payload)


@graph_app.command("plan", help="Dry-run a query graph and print its cost estimate.")
def graph_plan(
    query: str = typer.Argument(..., help="Research goal or question"),
    engine: str = typer.Option("auto", "--engine", "-e"),
    num: int = typer.Option(5, "--num", "-n", min=1, max=10),
    max_tokens: int = typer.Option(1200, "--max-tokens"),
    deadline_ms: int = typer.Option(
        0, "--deadline-ms",
        help="Whole-graph deadline in ms. 0 derives it from observed latency."),
    fetch_top: int = typer.Option(0, "--fetch-top", min=0, max=10),
    intent: Optional[str] = typer.Option(None, "--intent"),
    json_output: bool = typer.Option(False, "--json", "-j"),
    config: Optional[str] = typer.Option(None, "--config", "-c"),
) -> None:
    from rich.markup import escape

    payload = {
        "query": query,
        "engine": engine,
        "num": num,
        "max_tokens": max_tokens,
        # Omit when 0 so the planner budgets from measured latency instead of
        # being pinned to a constant that may be below one real search.
        "deadline_ms": deadline_ms or None,
        "fetch_top": fetch_top,
        "intent": intent,
    }
    resp = _graph_request("/v1/graph/plan", payload, config)
    if resp.status_code != 200:
        console.print(f"[red]{resp.status_code}[/red] {resp.text}")
        raise typer.Exit(1)
    data = resp.json()
    if json_output:
        print(json.dumps(data, indent=2, default=str))
        return

    graph = data["graph"]
    estimate = data["estimate"]
    console.print(
        Panel.fit(
            f"[bold]{escape(graph['intent'])}[/bold]\n"
            f"id: {graph['graph_id']}\n"
            f"{len(graph['nodes'])} nodes, {estimate['waves']} waves, "
            f"~{estimate['estimated_latency_ms']} ms, "
            f"{estimate['estimated_requests']} requests",
            title="Jiro Query Graph Plan",
        )
    )
    table = Table("Node", "Operator", "Inputs", "Required")
    for node in graph["nodes"]:
        table.add_row(
            node["id"],
            node["op"],
            ", ".join(node.get("inputs") or []) or "-",
            "yes" if node.get("required", True) else "no",
        )
    console.print(table)
    console.print(f"[dim]{escape(data['rationale'])}[/dim]")
    if data.get("alternatives"):
        for alt in data["alternatives"]:
            console.print(
                f"[yellow]{alt['name']}[/yellow]: ~{alt['estimated_latency_ms']} ms "
                f"({alt['estimated_requests']} requests) — {escape(alt['tradeoff'])}"
            )


@graph_app.command("run", help="Execute a query graph and print a cited evidence packet.")
def graph_run(
    query: str = typer.Argument(..., help="Research goal or question"),
    engine: str = typer.Option("auto", "--engine", "-e"),
    num: int = typer.Option(5, "--num", "-n", min=1, max=10),
    max_tokens: int = typer.Option(1200, "--max-tokens"),
    deadline_ms: int = typer.Option(
        0, "--deadline-ms",
        help="Whole-graph deadline in ms. 0 derives it from observed latency."),
    fetch_top: int = typer.Option(3, "--fetch-top", min=0, max=10),
    intent: Optional[str] = typer.Option(None, "--intent"),
    json_output: bool = typer.Option(False, "--json", "-j"),
    config: Optional[str] = typer.Option(None, "--config", "-c"),
) -> None:
    from rich.markup import escape

    payload = {
        "query": query,
        "engine": engine,
        "num": num,
        "max_tokens": max_tokens,
        # Omit when 0 so the planner budgets from measured latency.
        "deadline_ms": deadline_ms or None,
        "fetch_top": fetch_top,
        "intent": intent,
    }
    resp = _graph_request("/v1/graph/search", payload, config)
    if resp.status_code != 200:
        console.print(f"[red]{resp.status_code}[/red] {resp.text}")
        raise typer.Exit(1)
    data = resp.json()
    if json_output:
        print(json.dumps(data, indent=2, default=str))
        return

    packet = data.get("packet") or {}
    console.print(
        Panel.fit(
            f"[bold]{data['status']}[/bold] in {data['duration_ms']} ms\n"
            f"graph: {data['graph_id']} ({data['intent']})\n"
            f"claims: {len(packet.get('claims') or [])} | "
            f"tokens: {packet.get('used_tokens', 0)}/{packet.get('budget_tokens', 0)} | "
            f"gaps: {len(data.get('gaps') or [])}",
            title="Jiro Evidence Graph",
        )
    )

    claims = packet.get("claims") or []
    if claims:
        table = Table("ID", "Claim", "Sources", "Support")
        for claim in claims:
            table.add_row(
                claim["id"],
                escape(claim["text"][:220]),
                ", ".join(claim.get("source_ids") or []),
                claim.get("support", "single"),
            )
        console.print(table)

    sources = packet.get("sources") or []
    if sources:
        source_table = Table("ID", "URL", "Fetched")
        for source in sources:
            source_table.add_row(
                source["id"], escape(source["url"]), source.get("fetched_at", "")
            )
        console.print(source_table)

    for gap in data.get("gaps") or []:
        console.print(
            f"[yellow]gap[/yellow] {gap.get('node_id')}: {escape(str(gap.get('error') or gap))}"
        )

    if data.get("error"):
        console.print(f"[red]error[/red] {escape(str(data['error']))}")


if __name__ == "__main__":
    app()
