"""Fail when a published version reference drifts from ``pyproject.toml``.

The 0.5.1 release left the Helm chart, the JavaScript SDK, the npm wrapper and
CITATION.cff behind. A release is not a version bump in one file; this script is
the list of places a user can read the version from.

Usage:
    python scripts/check_version.py
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def _search(relative: str, pattern: str) -> str:
    match = re.search(pattern, _read(relative), re.MULTILINE)
    if not match:
        raise SystemExit(f"could not find a version in {relative}")
    return match.group(1)


def main() -> int:
    version = tomllib.loads(_read("pyproject.toml"))["project"]["version"]
    checks: list[tuple[str, str]] = [
        ("jiro/__init__.py", _search("jiro/__init__.py", r'^__version__\s*=\s*"([^"]+)"')),
        ("helm/Chart.yaml version", _search("helm/Chart.yaml", r"^version:\s*([^\s]+)")),
        ("helm/Chart.yaml appVersion", _search("helm/Chart.yaml", r'^appVersion:\s*"([^"]+)"')),
        ("helm/values.yaml tag", _search("helm/values.yaml", r'^\s+tag:\s*"([^"]+)"')),
        ("sdk/javascript/jiro-sdk.js", _search("sdk/javascript/jiro-sdk.js", r"const VERSION = '([^']+)'")),
        ("sdk/python/setup.py", _search("sdk/python/setup.py", r'version="([^"]+)"')),
        ("sdk/python/jiro_sdk.py", _search("sdk/python/jiro_sdk.py", r'^__version__\s*=\s*"([^"]+)"')),
        ("sdk/go/jiro.go", _search("sdk/go/jiro.go", r'const Version = "([^"]+)"')),
        ("npm/package.json", json.loads(_read("npm/package.json"))["version"]),
        ("sdk/javascript/package.json", json.loads(_read("sdk/javascript/package.json"))["version"]),
        ("npm/bin/jiro.js", _search("npm/bin/jiro.js", r"jirosearch>=([0-9.]+)")),
        ("CITATION.cff", _search("CITATION.cff", r"^version:\s*([^\s]+)")),
        ("openapi-3.1.json", json.loads(_read("openapi-3.1.json"))["info"]["version"]),
        ("jiro/mcp/apps/dashboard.html", _search("jiro/mcp/apps/dashboard.html", r'<span id="version">([^<]+)</span>')),
        ("llms.txt", _search("llms.txt", r"^- Version:\s*([0-9.]+)")),
        ("llms-full.txt", _search("llms-full.txt", r"^- Version:\s*([0-9.]+)")),
        ("README.md", _search("README.md", r'^\*\*v([0-9.]+) "[^"]+"\*\*')),
    ]

    if f"Jiro {version}" not in _read("data/site/meta.yaml"):
        checks.append(("data/site/meta.yaml", "missing"))

    failures = 0
    for label, found in checks:
        if found == version:
            print(f"ok       {label}: {found}")
        else:
            failures += 1
            print(f"MISMATCH {label}: {found} != {version}")

    if failures:
        print(f"\n{failures} version reference(s) do not match {version}")
        return 1
    print(f"\nall {len(checks)} version references match {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
