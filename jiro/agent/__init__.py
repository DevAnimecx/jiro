"""``jiro agent``: one-command autonomous research.

The pipeline chains memory recall, query planning, parallel search, source
reading, cross-source validation, cited synthesis and durable storage. It runs
without an LLM (deterministic extraction) and uses a configured model only to
choose entities from real results and write the prose answer.
"""

from jiro.agent.pipeline import AgentError, ResearchAgent
from jiro.agent.planner import Plan, build_plan
from jiro.agent.render import render_markdown, slugify, write_report
from jiro.agent.types import Cell, Report, Source, Step

__all__ = [
    "AgentError",
    "Cell",
    "Plan",
    "Report",
    "ResearchAgent",
    "Source",
    "Step",
    "build_plan",
    "render_markdown",
    "slugify",
    "write_report",
]
