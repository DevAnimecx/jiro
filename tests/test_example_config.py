"""``config.example.yaml`` is documentation people copy; it must stay true."""

from __future__ import annotations

from pathlib import Path

import yaml

from jiro.config import DEFAULT_CONFIG, Settings

EXAMPLE = Path(__file__).resolve().parents[1] / "config.example.yaml"


def _load() -> dict:
    return yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))


def test_example_covers_every_default_section() -> None:
    data = _load()
    missing = set(DEFAULT_CONFIG) - set(data)
    assert not missing, f"sections missing from config.example.yaml: {sorted(missing)}"
    unknown = set(data) - set(DEFAULT_CONFIG)
    assert not unknown, f"unknown sections in config.example.yaml: {sorted(unknown)}"


def test_example_has_no_removed_backends() -> None:
    text = EXAMPLE.read_text(encoding="utf-8").lower()
    assert "redis" not in text
    assert "postgres" not in text
    assert "cache:\n  path" not in text


def test_example_loads_as_settings(monkeypatch) -> None:
    monkeypatch.setenv("JIRO_CONFIG", str(EXAMPLE))
    settings = Settings.load()
    assert settings.cache_type in ("sqlite", "memory")
    assert settings.db_path.endswith("jiro.db")
