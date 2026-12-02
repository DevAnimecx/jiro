"""CLI UX regressions: default search routing, home screen and engines."""

from __future__ import annotations

import json

from rich.console import Console
from typer.testing import CliRunner

from jiro import cli
from jiro.cli_ui import COMMAND_GROUPS, home_screen


runner = CliRunner()


def _render(renderable) -> str:
    console = Console(record=True, width=100, force_terminal=False)
    console.print(renderable)
    return console.export_text()


def test_home_screen_shows_brand_and_next_steps() -> None:
    output = _render(home_screen(server_running=False))

    assert "The Agentic Era" in output
    assert "Start here" in output
    assert "jiro search" in output
    assert "jiro serve" in output
    assert "API not running" in output


def test_home_screen_reports_a_running_server() -> None:
    output = _render(home_screen(server_running=True))
    assert "API running" in output


def test_command_palette_covers_the_main_surfaces() -> None:
    names = {command.name for _, commands in COMMAND_GROUPS for command in commands}
    assert {"search", "agent", "memory", "serve", "connect", "engines"} <= names


def test_search_routes_a_bare_query_to_web(monkeypatch) -> None:
    calls: dict[str, object] = {}

    async def fake_search(q, *args, **kwargs):
        calls["q"] = q

    monkeypatch.setattr(cli, "_cli_search", fake_search)

    result = runner.invoke(cli.app, ["search", "hello", "--engine", "bing"])

    assert result.exit_code == 0, result.output
    assert calls["q"] == "hello"


def test_search_routes_flags_before_the_query(monkeypatch) -> None:
    calls: dict[str, object] = {}

    async def fake_search(q, *args, **kwargs):
        calls["q"] = q

    monkeypatch.setattr(cli, "_cli_search", fake_search)

    result = runner.invoke(cli.app, ["search", "--engine", "bing", "hello"])

    assert result.exit_code == 0, result.output
    assert calls["q"] == "hello"


def test_search_without_a_query_opens_interactive_mode(monkeypatch) -> None:
    called: list[bool] = []

    def fake_interactive(*args, **kwargs):
        called.append(True)

    monkeypatch.setattr(cli, "_interactive_search", fake_interactive)

    result = runner.invoke(cli.app, ["search"])

    assert result.exit_code == 0, result.output
    assert called == [True]


def test_unknown_engine_is_a_usage_error() -> None:
    result = runner.invoke(cli.app, ["search", "hello", "--engine", "nope"])

    assert result.exit_code == 2
    assert "Unknown engine" in result.output


def test_engines_json_lists_every_registered_engine() -> None:
    result = runner.invoke(cli.app, ["engines", "--json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    names = {engine["name"] for engine in payload["engines"]}
    assert payload["default"] == "google"
    assert {"google", "bing", "duckduckgo", "brave"} <= names
