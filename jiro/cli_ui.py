"""Jiro CLI — design system and Rich-powered components.

The CLI is the first thing most people touch, so it gets the same care as the
API: one palette, one voice, useful next steps, and no noise. Everything here
is import-safe (no network, no database) so commands can render before they do
work.
"""

from __future__ import annotations

import base64
import os
import shutil
import socket
import subprocess
import sys
import webbrowser
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional
from urllib.parse import urlparse

from rich import box
from rich.align import Align
from rich.console import Console, Group
from rich.panel import Panel
from rich.progress import (
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)
from rich.rule import Rule
from rich.style import Style
from rich.table import Table
from rich.text import Text

from jiro import __version__

# ``legacy_windows=False`` keeps Rich on its Unicode renderer instead of the
# Win32 console API, which writes through the ANSI code page (cp1252 in most
# locales) and cannot represent non-Latin text. Together with the UTF-8 stdio
# reconfigure in cli.py this lets CJK/Cyrillic/Arabic queries print safely.
_NO_COLOR = bool(os.environ.get("NO_COLOR"))
console = Console(legacy_windows=False, no_color=_NO_COLOR, highlight=False)
err_console = Console(
    legacy_windows=False, no_color=_NO_COLOR, highlight=False, stderr=True
)

# Brand palette. Keep these names stable: other CLI modules import them.
ORANGE = "#f97316"
PURPLE = "#a78bfa"
ORANGE2 = "#ea580c"
GREEN = "#62c073"
RED = "#e53e3e"
YELLOW = "#eab308"
CYAN = "#22d3ee"
DIM = "#6b7280"
SURFACE = "#1a1b23"
DARK = "#060608"


# ---------------------------------------------------------------------------
# Brand marks
# ---------------------------------------------------------------------------

_WORDMARK = [
    "     ██╗██╗██████╗  ██████╗",
    "     ██║██║██╔══██╗██╔═══██╗",
    "     ██║██║██████╔╝██║   ██║",
    "██   ██║██║██╔══██╗██║   ██║",
    "╚█████╔╝██║██║  ██║╚██████╔╝",
    " ╚════╝ ╚═╝╚═╝  ╚═╝ ╚═════╝",
]

_WORDMARK_COLORS = [ORANGE2, ORANGE, ORANGE, "#fb923c", ORANGE, ORANGE2]


def make_wordmark() -> Text:
    """The JIRO wordmark, line by line."""
    logo = Text()
    for line, color in zip(_WORDMARK, _WORDMARK_COLORS):
        logo.append(line + "\n", style=f"bold {color}")
    return logo


def make_logo() -> Panel:
    """Premium Jiro CLI logo and version line."""
    subtitle = Text()
    subtitle.append("  Receipts", style=f"bold {ORANGE}")
    subtitle.append(f"   v{__version__}", style=f"dim {DIM}")
    subtitle.append("\n  self-hosted · MIT · no account", style=f"dim {DIM}")

    return Panel(
        Group(make_wordmark(), subtitle),
        border_style=ORANGE,
        box=box.ROUNDED,
        padding=(0, 2),
    )


def make_logo_compact() -> Panel:
    """Compact logo for non-fullscreen contexts."""
    logo = Text()
    logo.append("  jiro", style=f"bold {ORANGE}")
    logo.append(f"  v{__version__}", style=f"dim {DIM}")
    logo.append("\n  Receipts", style=f"dim {DIM}")
    return Panel(logo, border_style=ORANGE, box=box.ROUNDED, padding=(0, 1))


def make_mini_logo() -> Text:
    """Small inline logo for headers."""
    t = Text()
    t.append("j", style=f"bold {ORANGE}")
    t.append("iro", style="bold white")
    return t


def make_brand_bar() -> Rule:
    """Brand-colored horizontal rule."""
    return Rule(style=ORANGE, align="center")


# ---------------------------------------------------------------------------
# Status lines
# ---------------------------------------------------------------------------

def _msg_text(msg: Any) -> str:
    """Coerce arbitrary payloads (e.g. FastAPI 422 detail lists) to text."""
    if isinstance(msg, str):
        return msg
    if isinstance(msg, list):
        parts = []
        for item in msg:
            if isinstance(item, dict):
                loc = ".".join(str(x) for x in item.get("loc", []) if x != "body")
                text = str(item.get("msg", item))
                parts.append(f"{loc}: {text}" if loc else text)
            else:
                parts.append(str(item))
        return "; ".join(parts)
    if isinstance(msg, dict):
        return str(msg)
    return str(msg)


def success(msg: Any) -> Text:
    t = Text()
    t.append("  ✓ ", style=f"bold {GREEN}")
    t.append(_msg_text(msg), style="bold white")
    return t


def error(msg: Any) -> Text:
    t = Text()
    t.append("  ✕ ", style=f"bold {RED}")
    t.append(_msg_text(msg), style=f"bold {RED}")
    return t


def warning(msg: Any) -> Text:
    t = Text()
    t.append("  ! ", style=f"bold {YELLOW}")
    t.append(_msg_text(msg), style=f"bold {YELLOW}")
    return t


def info(msg: Any) -> Text:
    t = Text()
    t.append("  › ", style=f"bold {CYAN}")
    t.append(_msg_text(msg), style="white")
    return t


def dim(msg: Any) -> Text:
    return Text(_msg_text(msg), style=f"dim {DIM}")


def accent(msg: Any) -> Text:
    return Text(_msg_text(msg), style=f"bold {ORANGE}")


def rule(title: str = "") -> Rule:
    if title:
        return Rule(Text(f" {title} ", style=f"bold {ORANGE}"), style=ORANGE, align="left")
    return Rule(style=ORANGE, align="center")


def step(num: int, total: int, label: str) -> Text:
    t = Text()
    t.append(f"  {num}/{total} ", style=f"bold {ORANGE}")
    t.append(label, style="bold white")
    return t


# ---------------------------------------------------------------------------
# Tables, badges, panels
# ---------------------------------------------------------------------------

def kv_table(pairs: list[tuple[str, str]], title: str = "") -> Table:
    t = Table(
        title=title if title else None,
        title_style=f"bold {ORANGE}",
        box=box.SIMPLE_HEAVY,
        show_header=False,
        padding=(0, 2),
        border_style=DIM,
    )
    t.add_column("Key", style=f"bold {CYAN}", width=16)
    t.add_column("Value", style="white")
    for k, v in pairs:
        t.add_row(k, v)
    return t


def badge(text: str, color: str = ORANGE) -> Text:
    t = Text()
    t.append(f" {text} ", style=f"bold white on {color}")
    return t


def error_panel(message: str, hint: Optional[str] = None, title: str = "Error") -> Panel:
    body = Text(message, style="white")
    if hint:
        body.append("\n\n")
        body.append(hint, style=f"dim {DIM}")
    return Panel(
        body,
        title=f"[bold {RED}]{title}[/]",
        border_style=RED,
        box=box.ROUNDED,
        padding=(0, 1),
    )


def success_panel(message: str, hint: Optional[str] = None, title: str = "Done") -> Panel:
    body = Text(message, style="white")
    if hint:
        body.append("\n\n")
        body.append(hint, style=f"dim {DIM}")
    return Panel(
        body,
        title=f"[bold {GREEN}]{title}[/]",
        border_style=GREEN,
        box=box.ROUNDED,
        padding=(0, 1),
    )


def info_panel(message: str, hint: Optional[str] = None, title: str = "Info") -> Panel:
    body = Text(message, style="white")
    if hint:
        body.append("\n\n")
        body.append(hint, style=f"dim {DIM}")
    return Panel(
        body,
        title=f"[bold {CYAN}]{title}[/]",
        border_style=CYAN,
        box=box.ROUNDED,
        padding=(0, 1),
    )


def next_steps(items: Iterable[str], title: str = "Next") -> Panel:
    table = Table.grid(padding=(0, 1))
    table.add_column(style=f"bold {ORANGE}", width=2)
    table.add_column(style="white")
    for item in items:
        table.add_row("→", item)
    return Panel(
        table,
        title=f"[bold {ORANGE}]{title}[/]",
        border_style=DIM,
        box=box.ROUNDED,
        padding=(0, 1),
    )


# ---------------------------------------------------------------------------
# Search results
# ---------------------------------------------------------------------------

def _clean(text: Any, limit: int = 0) -> str:
    value = " ".join(str(text or "").split())
    if limit and len(value) > limit:
        value = value[: max(0, limit - 1)].rstrip() + "…"
    return value


def _result_url(item: dict[str, Any]) -> str:
    return str(item.get("link") or item.get("url") or "").strip()


def _link_style(url: str) -> Style:
    return Style(link=url) if url else Style()


def _domain(url: str) -> str:
    try:
        host = urlparse(url).netloc
    except Exception:
        host = ""
    return host[4:] if host.startswith("www.") else host


def search_result_card(
    query: str,
    results: list[dict[str, Any]],
    engine: str = "google",
    cached: bool = False,
    time_taken: float = 0.0,
    max_results: int = 10,
) -> Panel:
    """A search result panel built for scanning and click-through."""
    header = Text()
    header.append("  ")
    header.append(f" {engine.upper()} ", style=f"bold white on {CYAN}")
    if cached:
        header.append(" ")
        header.append(" CACHED ", style=f"bold {DARK} on {GREEN}")
    header.append(f"  {len(results)} results", style=f"dim {DIM}")
    if time_taken:
        header.append(f"  ·  {format_duration(time_taken)}", style=f"dim {DIM}")
    header.append("\n  ")
    header.append(query, style="bold white")

    table = Table(
        box=box.SIMPLE,
        show_header=False,
        padding=(0, 1),
        expand=True,
    )
    table.add_column("#", justify="right", style=f"bold {ORANGE}", width=3)
    table.add_column("Result", ratio=1)

    for index, item in enumerate(results[:max_results], 1):
        url = _result_url(item)
        title = _clean(item.get("title") or url or "Untitled", 110)
        snippet = _clean(item.get("snippet") or item.get("description") or "", 190)
        domain = _domain(url)
        position = item.get("position") or index

        cell = Text()
        cell.append(title, style="bold white")
        if url:
            cell.stylize(_link_style(url), 0, len(title))
        if domain:
            cell.append(f"\n{domain}", style=CYAN)
        if snippet:
            cell.append(f"\n{snippet}", style=f"dim {DIM}")
        table.add_row(str(position), cell)

    body: list[Any] = [header, Text("")]
    if results:
        body.append(table)
        top = _result_url(results[0])
        footer = Text()
        footer.append("  top  ", style=f"dim {DIM}")
        footer.append(top, style=f"{CYAN}")
        if top:
            footer.stylize(_link_style(top), len(footer) - len(top), len(footer))
        body.append(footer)
    else:
        body.append(
            Text(
                "  No results. Try another engine or a shorter query.",
                style=f"bold {YELLOW}",
            )
        )
        body.append(Text('  jiro search "..." --engine bing', style=f"dim {DIM}"))

    return Panel(
        Group(*body),
        border_style=DIM,
        box=box.ROUNDED,
        padding=(0, 1),
    )


def scrape_result_card(
    title: str,
    url: str,
    content: str,
    max_chars: int = 3000,
) -> Panel:
    header = Text()
    header.append("  ")
    header.append(_clean(title, 70) or "Scraped page", style="bold white")
    if url:
        header.stylize(_link_style(url), 2, 2 + len(_clean(title, 70) or "Scraped page"))
    header.append("\n  ")
    header.append(url, style=CYAN)
    if url:
        header.stylize(_link_style(url), len(header) - len(url), len(header))

    display_content = content[:max_chars]
    if len(content) > max_chars:
        display_content += f"\n\n… [{len(content) - max_chars:,} more characters]"

    footer = Text(
        f"  {len(content):,} characters · {len(content.splitlines()):,} lines",
        style=f"dim {DIM}",
    )

    return Panel(
        Group(header, Text(""), Text(display_content, style="white"), Text(""), footer),
        border_style=DIM,
        box=box.ROUNDED,
        padding=(0, 1),
    )


# ---------------------------------------------------------------------------
# Progress
# ---------------------------------------------------------------------------

def format_duration(seconds: float) -> str:
    if seconds < 1:
        return f"{seconds * 1000:.0f} ms"
    if seconds < 60:
        return f"{seconds:.2f} s"
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes}m {rest:02d}s"


@contextmanager
def search_progress(engine: str, query: str):
    """A transient spinner with elapsed time. Silent when stdout is piped."""
    if not console.is_terminal:
        yield None
        return
    with Progress(
        SpinnerColumn(style=ORANGE),
        TextColumn("[bold white]{task.description}"),
        TimeElapsedColumn(),
        console=console,
        transient=True,
    ) as progress:
        progress.add_task(
            f"Searching {engine} · {_clean(query, 56)}",
            total=None,
        )
        yield progress


@contextmanager
def work_progress(message: str):
    """Transient spinner for one-shot commands. Silent when piped."""
    if not console.is_terminal:
        yield None
        return
    with console.status(Text(f"  {message}", style=f"dim {DIM}"), spinner="dots"):
        yield


# ---------------------------------------------------------------------------
# Home screen and command palette
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CommandInfo:
    name: str
    summary: str


COMMAND_GROUPS: tuple[tuple[str, tuple[CommandInfo, ...]], ...] = (
    (
        "Search",
        (
            CommandInfo("search", "search 9 engines"),
            CommandInfo("scrape", "read a page"),
            CommandInfo("engines", "list engines"),
        ),
    ),
    (
        "Research",
        (
            CommandInfo("agent", "one-command cited report"),
            CommandInfo("ask", "answer with citations"),
            CommandInfo("verify", "claim + packet receipts"),
            CommandInfo("ai", "providers + setup"),
            CommandInfo("graph", "query graph"),
            CommandInfo("memory", "inspect memory"),
            CommandInfo("thread", "durable research"),
            CommandInfo("watch", "watch the web"),
            CommandInfo("trust", "source reputation"),
        ),
    ),
    (
        "Data",
        (
            CommandInfo("query", "SQL-like web queries"),
            CommandInfo("collections", "private file/URL search"),
            CommandInfo("audit", "provenance ledger + packs"),
            CommandInfo("tasks", "durable tasks"),
            CommandInfo("social", "12 social platforms"),
        ),
    ),
    (
        "Server",
        (
            CommandInfo("up", "server + workbench"),
            CommandInfo("serve", "API + MCP"),
            CommandInfo("status", "system status"),
            CommandInfo("doctor", "diagnostics"),
            CommandInfo("config", "configuration"),
            CommandInfo("keys", "API keys"),
            CommandInfo("logs", "logs"),
            CommandInfo("bench", "benchmark"),
        ),
    ),
    (
        "Setup",
        (
            CommandInfo("connect", "wire an MCP client"),
            CommandInfo("migrate", "Google CSE migration"),
            CommandInfo("setup", "configure everything"),
            CommandInfo("update", "update Jiro"),
            CommandInfo("mcp", "MCP server"),
            CommandInfo("plugins", "engine plugins"),
        ),
    ),
)


def command_palette() -> Panel:
    table = Table.grid(padding=(0, 2))
    table.add_column(style=f"bold {ORANGE}", width=10, no_wrap=True)
    table.add_column(style="white")
    for group, commands in COMMAND_GROUPS:
        line = Text()
        for index, command in enumerate(commands):
            if index:
                line.append("  ", style=f"dim {DIM}")
            line.append(command.name, style="bold white")
        table.add_row(group, line)
    return Panel(
        table,
        title=f"[bold {ORANGE}]Commands[/]",
        subtitle="[dim]jiro <command> --help[/]",
        border_style=DIM,
        box=box.ROUNDED,
        padding=(0, 1),
    )


def detect_server(host: str = "127.0.0.1", port: int = 8000, timeout: float = 0.15) -> bool:
    """Return True when something accepts a TCP connection on host:port."""
    if host in ("0.0.0.0", "::", ""):
        host = "127.0.0.1"
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def home_screen(server_running: Optional[bool] = None) -> Group:
    """The no-args dashboard: what Jiro is, what to run, where to go."""
    if server_running is None:
        server_running = detect_server()

    quick = Table.grid(padding=(0, 2))
    quick.add_column(style=f"bold {ORANGE}", width=2, no_wrap=True)
    quick.add_column(style="bold white", no_wrap=False)
    quick.add_column(style=f"dim {DIM}", no_wrap=False)
    quick.add_row(
        "1",
        'jiro search "compare vector databases"',
        "9 engines, one command",
    )
    quick.add_row(
        "2",
        'jiro agent "EU AI Act labeling rules"',
        "cited report + memory",
    )
    quick.add_row("3", "jiro serve", "API + MCP on :8000")
    quick.add_row("4", "jiro connect", "wire into Claude, Cursor, Codex")

    status = Text()
    if server_running:
        status.append("  ● ", style=f"bold {GREEN}")
        status.append("API running", style=f"bold {GREEN}")
        status.append("  http://127.0.0.1:8000", style=f"dim {DIM}")
        status.append("  ·  ", style=f"dim {DIM}")
        status.append("jiro status", style=f"bold {CYAN}")
    else:
        status.append("  ○ ", style=f"dim {DIM}")
        status.append("API not running", style=f"dim {DIM}")
        status.append("  ·  start with ", style=f"dim {DIM}")
        status.append("jiro serve", style=f"bold {CYAN}")

    footer = Text()
    footer.append("  jiro --help", style=f"bold {ORANGE}")
    footer.append(" for every command  ·  ", style=f"dim {DIM}")
    footer.append("jiro doctor", style=f"bold {ORANGE}")
    footer.append(" if something feels off", style=f"dim {DIM}")

    return Group(
        make_logo() if console.width >= 80 else make_logo_compact(),
        Text(""),
        Panel(
            quick,
            title=f"[bold {ORANGE}]Start here[/]",
            border_style=DIM,
            box=box.ROUNDED,
            padding=(0, 1),
        ),
        Text(""),
        command_palette(),
        Text(""),
        status,
        Text(""),
        footer,
    )


def interactive_help() -> Panel:
    table = Table.grid(padding=(0, 2))
    table.add_column(style=f"bold {ORANGE}", width=14, no_wrap=True)
    table.add_column(style="white")
    rows = [
        ("/engine <name>", "switch engine (google, bing, brave, …)"),
        ("/num <n>", "results per query"),
        ("/json", "toggle raw JSON output"),
        ("/open", "toggle opening the top result"),
        ("/copy", "toggle copying the top URL"),
        ("/clear", "clear the screen"),
        ("/help", "show this panel"),
        ("/quit", "leave interactive mode"),
    ]
    for key, value in rows:
        table.add_row(key, value)
    return Panel(
        table,
        title=f"[bold {ORANGE}]Interactive search[/]",
        subtitle="[dim]Enter runs a search · Ctrl+C clears the line[/]",
        border_style=DIM,
        box=box.ROUNDED,
        padding=(0, 1),
    )


def prompt_query(
    engine: str,
    num: int,
    toolbar: Optional[Callable[[], str]] = None,
    history_path: Optional[Path] = None,
) -> str:
    """Prompt with history, completion and a live toolbar when available."""
    # prompt_toolkit needs a real console. Piped input (scripts, CI) falls back
    # to a plain readline prompt instead of crashing on a missing screen buffer.
    if not sys.stdin.isatty():
        return console.input(accent("jiro ❯ "))

    try:
        from prompt_toolkit import PromptSession
        from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
        from prompt_toolkit.completion import WordCompleter
        from prompt_toolkit.history import FileHistory
        from prompt_toolkit.styles import Style as PromptStyle
    except Exception:
        return console.input(accent("jiro ❯ "))

    path = history_path or (Path.home() / ".jiro" / "search_history")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        path = Path(os.devnull)

    commands = [
        "/engine", "/num", "/json", "/open", "/clear", "/help", "/quit",
        "google", "bing", "duckduckgo", "brave", "youtube", "amazon", "ebay",
        "yandex", "baidu",
    ]
    session = PromptSession(
        history=FileHistory(str(path)),
        auto_suggest=AutoSuggestFromHistory(),
        completer=WordCompleter(commands, ignore_case=True, sentence=True),
        complete_while_typing=True,
        style=PromptStyle.from_dict(
            {
                "prompt": f"bold {ORANGE}",
                "bottom-toolbar": f"bg:{SURFACE} {DIM}",
                "bottom-toolbar.text": f"bg:{SURFACE} {DIM}",
            }
        ),
        bottom_toolbar=toolbar
        or (lambda: f" engine {engine} · num {num} · /help "),
    )
    return session.prompt([("class:prompt", "jiro ❯ ")])


# ---------------------------------------------------------------------------
# Clipboard and browser
# ---------------------------------------------------------------------------

def copy_to_clipboard(text: str) -> bool:
    """Copy text using the platform clipboard, then OSC 52 as a fallback."""
    if not text:
        return False

    candidates: list[list[str]] = []
    if sys.platform == "win32":
        candidates.append(["clip"])
    elif sys.platform == "darwin":
        candidates.append(["pbcopy"])
    else:
        if shutil.which("wl-copy"):
            candidates.append(["wl-copy"])
        if shutil.which("xclip"):
            candidates.append(["xclip", "-selection", "clipboard"])
        if shutil.which("xsel"):
            candidates.append(["xsel", "--clipboard", "--input"])

    for command in candidates:
        try:
            result = subprocess.run(
                command,
                input=text.encode("utf-8"),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
            if result.returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            continue

    # OSC 52 works over SSH and in most modern terminals. It is best-effort:
    # a terminal that ignores it does not error, so report success only when
    # stdout is an actual terminal.
    if sys.stdout.isatty():
        try:
            payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
            sys.stdout.write(f"\033]52;c;{payload}\a")
            sys.stdout.flush()
            return True
        except OSError:
            return False
    return False


def open_url(url: str) -> bool:
    if not url:
        return False
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Serve panel
# ---------------------------------------------------------------------------

def serve_panel(
    host: str,
    port: int,
    auth_enabled: bool,
    db_path: Optional[str] = None,
) -> Panel:
    display_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    base = f"http://{display_host}:{port}"

    table = Table.grid(padding=(0, 2))
    table.add_column(style=f"bold {ORANGE}", width=10, no_wrap=True)
    table.add_column(style="white")
    rows = [
        ("Workbench", f"{base}/workbench"),
        ("API", base),
        ("Docs", f"{base}/docs"),
        ("MCP", f"{base}/mcp"),
        ("Health", f"{base}/health"),
    ]
    for label, value in rows:
        link = Text(value, style=CYAN)
        link.stylize(_link_style(value), 0, len(value))
        table.add_row(label, link)

    auth = Text()
    if auth_enabled:
        auth.append(" enabled", style=f"bold {YELLOW}")
    else:
        auth.append(" off", style=f"bold {GREEN}")
        auth.append(" · loopback only", style=f"dim {DIM}")
    table.add_row("Auth", auth)

    if db_path:
        table.add_row("SQLite", Text(db_path, style=f"dim {DIM}"))

    title = Text()
    title.append("jiro ", style=f"bold {ORANGE}")
    title.append(f"v{__version__}", style="bold white")
    title.append("  ·  serving", style=f"dim {DIM}")

    footer = Text("  Press Ctrl+C to stop", style=f"dim {DIM}")
    return Panel(
        Group(table, Text(""), footer),
        title=title,
        border_style=ORANGE,
        box=box.ROUNDED,
        padding=(0, 1),
    )


# ---------------------------------------------------------------------------
# Misc
# ---------------------------------------------------------------------------

def spinner_text(msg: str) -> Text:
    return Text(f"  {msg}…", style=f"dim {DIM}")


def launch_animation() -> None:
    console.print()
    console.print(Align.center(make_mini_logo()), style="bold")
    console.print()


def health_bar(passed: int, total: int, width: int = 20) -> Text:
    total = max(1, total)
    filled = round(width * passed / total)
    bar = Text()
    bar.append("  ")
    bar.append("█" * filled, style=f"bold {GREEN}")
    bar.append("░" * (width - filled), style=f"dim {DIM}")
    bar.append(f"  {passed}/{total}", style="bold white")
    return bar
