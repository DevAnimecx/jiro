"""The YAML under ``data/`` feeds the website; broken or stale data is a bug."""

from __future__ import annotations

from pathlib import Path

import yaml

from jiro import __version__

DATA = Path(__file__).resolve().parents[1] / "data"


def _load_all(folder: str) -> list[tuple[Path, dict]]:
    loaded = []
    for path in sorted((DATA / folder).glob("*.yaml")):
        loaded.append((path, yaml.safe_load(path.read_text(encoding="utf-8"))))
    return loaded


def test_every_data_yaml_parses() -> None:
    files = list(DATA.rglob("*.yaml"))
    assert files, "data/ is empty"
    for path in files:
        assert isinstance(yaml.safe_load(path.read_text(encoding="utf-8")), dict), path


def test_feature_ids_are_unique_and_ordered() -> None:
    features = _load_all("features")
    ids = [data["id"] for _, data in features]
    assert len(ids) == len(set(ids))
    for path, data in features:
        assert data["title"] and data["description"], path
        assert isinstance(data["highlights"], list) and data["highlights"], path


def test_changelog_covers_the_current_version() -> None:
    entries = _load_all("changelog")
    versions = {}
    for path, data in entries:
        assert data["version"] == path.stem.lstrip("v"), path
        assert data["changes"], path
        versions[data["version"]] = data
    assert __version__ in versions, f"no data/changelog entry for {__version__}"
    latest = versions[__version__]
    assert latest["install"].endswith(__version__)


def test_pricing_is_still_free() -> None:
    entries = _load_all("pricing")
    for path, data in entries:
        assert data["price"] == 0, path
    free = next(data for path, data in entries if path.name == "free.yaml")
    assert any("no tiers" in feature.lower() for feature in free["features"])


def test_no_stale_tool_count() -> None:
    stale = (
        "24 MCP tools",
        "25 MCP tools",
        "26 MCP tools",
        "24 tools",
        "25 tools",
        "26 tools",
        "25-tool",
        "26-tool",
    )
    for path in DATA.rglob("*.yaml"):
        text = path.read_text(encoding="utf-8")
        for marker in stale:
            assert marker not in text, f"{marker!r} in {path}"


def _current_public_docs() -> list[Path]:
    root = DATA.parent
    files = [
        root / "README.md",
        root / "MCP.md",
        root / "llms.txt",
        root / "llms-full.txt",
        root / "npm" / "README.md",
        root / "docker" / "README.md",
    ]
    files.extend((root / "docs").glob("*.md"))
    files.extend((root / "docs" / "comparisons").glob("*.md"))
    files.extend((root / "benchmarks" / "standard").glob("*.md"))
    for folder in ("features", "pricing", "comparisons", "site", "blog"):
        files.extend((DATA / folder).glob("*.yaml"))
    return sorted(set(files))


def test_documented_counts_match_registry() -> None:
    """Public docs must agree with the registries the product actually ships."""
    import re

    from jiro.ai.tools import MCP_MINIMAL_TOOLS, mcp_tools
    from jiro.scraping.engine_catalog import BUILTIN_ENGINE_NAMES
    from jiro.scraping.social_catalog import SOCIAL_PLATFORMS

    expected = {
        "tools": {len(mcp_tools()), len(MCP_MINIMAL_TOOLS)},
        "engines": {len(BUILTIN_ENGINE_NAMES)},
        "social": {len(SOCIAL_PLATFORMS)},
    }
    patterns = {
        "tools": re.compile(r"\b(\d+)[ -](?:MCP[ -])?tools?\b", re.IGNORECASE),
        "engines": re.compile(r"\b(\d+)\s+(?:search\s+)?engines?\b", re.IGNORECASE),
        "social": re.compile(r"\b(\d+)\s+social\s+platforms?\b", re.IGNORECASE),
    }
    root = DATA.parent
    for path in _current_public_docs():
        text = path.read_text(encoding="utf-8")
        for kind, pattern in patterns.items():
            for match in pattern.finditer(text):
                value = int(match.group(1))
                assert value in expected[kind], (
                    f"{match.group(0)!r} in {path.relative_to(root)} does not match "
                    f"code count(s) {sorted(expected[kind])}"
                )

    readme = (root / "README.md").read_text(encoding="utf-8")
    assert f"{len(mcp_tools())} MCP tools" in readme
    assert f"{len(BUILTIN_ENGINE_NAMES)} search engines" in readme
    assert f"{len(SOCIAL_PLATFORMS)} social platforms" in readme
