"""The checked-in OpenAPI document must match the routes it claims to describe.

``openapi-3.1.json`` is a published artifact: SDKs and API clients read it
without starting the server. It silently drifted to 108 paths while the app
served 115, so this test pins the path set and the version.
"""

from __future__ import annotations

import json
from pathlib import Path

from jiro import __version__
from jiro.config import Settings
from jiro.server import create_app

SPEC = Path(__file__).resolve().parents[1] / "openapi-3.1.json"


def _app_paths() -> set[str]:
    app = create_app(Settings())
    return set(app.openapi()["paths"])


def test_checked_in_spec_exists_and_parses() -> None:
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    assert spec["openapi"].startswith("3.")
    assert spec["info"]["version"] == __version__


def test_checked_in_spec_lists_every_route() -> None:
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    documented = set(spec["paths"])
    served = _app_paths()
    missing = served - documented
    extra = documented - served
    assert not missing, f"routes missing from openapi-3.1.json: {sorted(missing)}"
    assert not extra, f"openapi-3.1.json documents routes that do not exist: {sorted(extra)}"
