"""``jiro agent``: one-command autonomous research.

The pipeline chains memory recall, query planning, parallel search, source
reading, cross-source validation, cited synthesis and durable storage. It runs
without an LLM (deterministic extraction) and uses a configured model only to
choose entities from real results and write the prose answer.
"""

from jiro._lazy import lazy_exports

_PIPELINE = "jiro.agent.pipeline"
_PLANNER = "jiro.agent.planner"
_RENDER = "jiro.agent.render"
_TYPES = "jiro.agent.types"

lazy_exports(globals(), {
    "AgentError": _PIPELINE,
    "ResearchAgent": _PIPELINE,
    "Plan": _PLANNER,
    "build_plan": _PLANNER,
    "render_markdown": _RENDER,
    "slugify": _RENDER,
    "write_report": _RENDER,
    "Cell": _TYPES,
    "Report": _TYPES,
    "Source": _TYPES,
    "Step": _TYPES,
})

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
