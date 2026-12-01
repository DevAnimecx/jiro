"""``python -m jiro.mcp`` compatibility entry point."""

from __future__ import annotations

from .server import run_mcp_stdio

if __name__ == "__main__":
    run_mcp_stdio()
