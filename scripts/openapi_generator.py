"""Regenerate ``openapi-3.1.json`` from the FastAPI app.

The old version of this file hand-wrote a schema for endpoints that no longer
exist (``/v1/search``) and listed a hosted production server. A generated spec
cannot drift from the routes it describes.

Usage:
    python scripts/openapi_generator.py [output_dir]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from jiro.config import Settings
from jiro.server import create_app


def generate(output_dir: str = ".") -> Path:
    app = create_app(Settings.load())
    spec = app.openapi()
    path = Path(output_dir) / "openapi-3.1.json"
    path.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    return path


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "."
    print(f"wrote {generate(target)}")
