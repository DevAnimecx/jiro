"""Scheduler surface for live web monitoring.

The loop lives in :mod:`jiro.watch.app` next to the composition helpers. This
module exists so embedders can import the scheduler without pulling in the CLI
or the server wiring.
"""

from __future__ import annotations

from jiro.watch.app import watch_scheduler_loop

__all__ = ["watch_scheduler_loop"]
