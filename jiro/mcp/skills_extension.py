"""MCP skills extension (``io.modelcontextprotocol/skills``).

A skill is a named ``SKILL.md`` document: YAML frontmatter plus a markdown
body. Documents are embedded in the package so they survive a wheel install,
and are served three ways:

* ``skill://jiro/<name>`` resources (plus a ``/SKILL.md`` alias),
* ``skills/list`` / ``skills/get`` JSON-RPC methods,
* read-only ``GET /mcp/skills`` endpoints for clients and humans.

Every document has a SHA-256 digest. The manifest exposes those digests so a
client can detect when a skill changed and re-pull only what moved.
"""

from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Mapping, Optional

from fastapi import APIRouter
from fastapi.responses import JSONResponse, PlainTextResponse

from . import extensions
from .protocol import INVALID_PARAMS, LIST_TTL_MS

_EXTENSION_ID = extensions.SKILLS
MANIFEST_VERSION = "1.0.0"
URI_PREFIX = "skill://jiro/"

_SKILLS: Dict[str, Dict[str, str]] = {
    "research": {
        "description": "For competitive research, fan out into sub-queries and use deep research instead of a single bare search.",
        "version": "1.0.0",
        "content": (
            "---\n"
            "name: research\n"
            "description: For competitive research, fan out into sub-queries and use deep research instead of a single bare search.\n"
            "version: 1.0.0\n"
            "tags: [research, planning, citations]\n"
            "---\n"
            "\n"
            "# Research playbook\n"
            "\n"
            "For competitive research, break the question into five sub-queries\n"
            "and run them in parallel. Do not send the whole question to a single\n"
            "bare `search` call.\n"
            "\n"
            "1. Call `plan_search` to size the work before spending tokens.\n"
            "2. Use `ai_search` (cited research) or `search_graph` (evidence\n"
            "   packet) for the fan-out. Use `search` only for narrow lookups.\n"
            "3. Read the top sources with `scrape`; snippets are not evidence.\n"
            "4. When sources disagree, report both and say why.\n"
            "5. Cite every claim with its URL or `source_id`.\n"
        ),
    },
    "social": {
        "description": "For social sentiment, call social_search across Reddit, X and LinkedIn in parallel, then deduplicate authors.",
        "version": "1.0.0",
        "content": (
            "---\n"
            "name: social\n"
            "description: For social sentiment, call social_search across Reddit, X and LinkedIn in parallel, then deduplicate authors.\n"
            "version: 1.0.0\n"
            "tags: [social, sentiment]\n"
            "---\n"
            "\n"
            "# Social sentiment playbook\n"
            "\n"
            "For social sentiment, run `social_search` on Reddit, X and LinkedIn\n"
            "in parallel. One platform is an anecdote; three are a signal.\n"
            "\n"
            "1. Keep the same query and window on every platform.\n"
            "2. Deduplicate cross-posted authors before counting sentiment.\n"
            "3. Separate official accounts from customers and critics.\n"
            "4. Quote representative posts with links; do not paraphrase a\n"
            "   whole thread into one claim.\n"
            "5. Scrape individual posts with `social_scrape` only when the\n"
            "   snippet is not enough to judge sentiment.\n"
        ),
    },
    "stealth": {
        "description": "If a scrape returns 403 or a bot wall, retry once with the stealth fetcher when configured, then stop.",
        "version": "1.0.0",
        "content": (
            "---\n"
            "name: stealth\n"
            "description: If a scrape returns 403 or a bot wall, retry once with the stealth fetcher when configured, then stop.\n"
            "version: 1.0.0\n"
            "tags: [scraping, reliability]\n"
            "---\n"
            "\n"
            "# Stealth escalation\n"
            "\n"
            "When `scrape` fails with 403, 429 or a bot-check page:\n"
            "\n"
            "1. Retry once with the stealth fetcher enabled in server config\n"
            "   (`scraping.stealth`). Pass the same URL and format.\n"
            "2. If the second attempt fails, stop. Do not loop more than twice.\n"
            "3. Report the failure and the status code. Offer an alternative\n"
            "   source instead of inventing content.\n"
            "4. Never treat a CAPTCHA page as the target page's content.\n"
        ),
    },
    "freshness": {
        "description": "For time-sensitive questions, set time_range=day or week and include the publish date in every citation.",
        "version": "1.0.0",
        "content": (
            "---\n"
            "name: freshness\n"
            "description: For time-sensitive questions, set time_range=day or week and include the publish date in every citation.\n"
            "version: 1.0.0\n"
            "tags: [freshness, dating]\n"
            "---\n"
            "\n"
            "# Freshness playbook\n"
            "\n"
            "For time-sensitive questions, constrain the search window instead of\n"
            "filtering dates after the fact.\n"
            "\n"
            "1. Pass `time_range=day` for breaking news and `week` for recent\n"
            "   developments. `month` and `year` exist for slower topics.\n"
            "2. Put the publish date next to every cited claim. An undated claim\n"
            "   is unverified, not current.\n"
            "3. When a page has no date, say so and prefer a dated source.\n"
            "4. Do not present stale results as live. If the freshest source is\n"
            "   a week old, say that.\n"
        ),
    },
    "citation": {
        "description": "When synthesising, cite every claim with a source_id or URL from the evidence packet and keep quotes short.",
        "version": "1.0.0",
        "content": (
            "---\n"
            "name: citation\n"
            "description: When synthesising, cite every claim with a source_id or URL from the evidence packet and keep quotes short.\n"
            "version: 1.0.0\n"
            "tags: [citations, synthesis]\n"
            "---\n"
            "\n"
            "# Citation rules\n"
            "\n"
            "1. Every factual sentence gets a citation: a `source_id` from the\n"
            "   evidence packet or the source URL.\n"
            "2. A citation must point to the page that states the claim, not a\n"
            "   search result page or an aggregator.\n"
            "3. Keep direct quotes short and put them in quotation marks.\n"
            "4. If a claim has no source, label it as your inference or remove it.\n"
            "5. When sources conflict, cite both and say which one is fresher or\n"
            "   better corroborated.\n"
        ),
    },
    "memory": {
        "description": "Before searching, check memory_search when the server advertises it; reuse a hit above 0.9 similarity.",
        "version": "1.0.0",
        "content": (
            "---\n"
            "name: memory\n"
            "description: Before searching, check memory_search when the server advertises it; reuse a hit above 0.9 similarity.\n"
            "version: 1.0.0\n"
            "tags: [memory, caching]\n"
            "requires: [memory]\n"
            "---\n"
            "\n"
            "# Memory-first workflow\n"
            "\n"
            "When the server advertises the memory capability:\n"
            "\n"
            "1. Call `memory_search` before spending a search budget.\n"
            "2. If the best hit is above 0.9 similarity, reuse it and state when\n"
            "   it was last verified.\n"
            "3. Between 0.7 and 0.9, use the prior findings as leads but verify\n"
            "   the key claims against live sources.\n"
            "4. Below 0.7, search fresh.\n"
            "5. After researching, store the result so the next run is cheaper.\n"
        ),
    },
}


def register() -> None:
    extensions.register(_EXTENSION_ID, {
        "count": len(_SKILLS),
        "contentType": "text/markdown",
        "manifest": "sha256",
        "manifestVersion": MANIFEST_VERSION,
    })


def manifest(content: str) -> str:
    return "sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest()


def skill_uri(name: str) -> str:
    return f"{URI_PREFIX}{name}"


def _meta(name: str) -> Dict[str, Any]:
    skill = _SKILLS[name]
    uri = skill_uri(name)
    return {
        "name": name,
        "description": skill["description"],
        "version": skill["version"],
        "manifest": manifest(skill["content"]),
        "uri": uri,
        "resources": [uri, f"{uri}/SKILL.md"],
    }


def manifest_document() -> Dict[str, Any]:
    """Digest-only view; clients poll this to detect changed skills."""
    return {
        "manifestVersion": MANIFEST_VERSION,
        "algorithm": "sha256",
        "skills": [
            {
                "name": name,
                "uri": skill_uri(name),
                "version": _SKILLS[name]["version"],
                "manifest": manifest(_SKILLS[name]["content"]),
            }
            for name in sorted(_SKILLS)
        ],
    }


def list_skills() -> Dict[str, Any]:
    return {
        "skills": [_meta(name) for name in sorted(_SKILLS)],
        "manifest": manifest_document(),
        "ttlMs": LIST_TTL_MS,
        "cacheScope": "public",
    }


def _invalid(message: str, **data: Any):
    from .server import MCPError

    return MCPError(INVALID_PARAMS, message, data=data or None)


def _resolve_name(value: str) -> Optional[str]:
    """Accept a bare name or any supported ``skill://`` URI form."""
    value = value.strip()
    if value in _SKILLS:
        return value
    if not value.startswith("skill://"):
        return None
    rest = value[len("skill://"):]
    if rest.startswith("jiro/"):
        rest = rest[len("jiro/"):]
    name, _, filename = rest.partition("/")
    if filename not in ("", "SKILL.md"):
        return None
    return name if name in _SKILLS else None


def get_skill(params: Mapping[str, Any]) -> Dict[str, Any]:
    raw = params.get("name") or params.get("uri")
    if not isinstance(raw, str) or not raw.strip():
        raise _invalid("'name' must be a non-empty string")
    name = _resolve_name(raw)
    if name is None:
        raise _invalid(f"unknown skill: {raw}", available=sorted(_SKILLS))
    meta = _meta(name)
    meta["content"] = _SKILLS[name]["content"]
    meta["mimeType"] = "text/markdown"
    return meta


def skill_resources() -> List[Dict[str, Any]]:
    return [
        {
            "uri": skill_uri(name),
            "name": f"{name} skill",
            "description": _SKILLS[name]["description"],
            "mimeType": "text/markdown",
        }
        for name in sorted(_SKILLS)
    ]


def read_skill(uri: str) -> Optional[Dict[str, Any]]:
    """Return a resource-read result for a ``skill://jiro/<name>`` URI."""
    if not uri.startswith("skill://"):
        return None
    name = _resolve_name(uri)
    if name is None:
        return None
    content = _SKILLS[name]["content"]
    return {
        "contents": [{
            "uri": skill_uri(name),
            "mimeType": "text/markdown",
            "text": content,
            "_meta": {"manifest": manifest(content)},
        }]
    }


async def handle(server: Any, method: str, params: Mapping[str, Any]) -> Dict[str, Any]:
    if method == "skills/list":
        return list_skills()
    if method == "skills/get":
        return get_skill(params)
    raise _invalid(f"unsupported skills method: {method}")


# --------------------------------------------------------------------- REST

def create_skills_router() -> APIRouter:
    """Read-only HTTP views of the same documents the MCP methods serve."""
    router = APIRouter(tags=["mcp"])

    @router.get("/mcp/skills", summary="List MCP skills and digests")
    async def skills_index() -> Dict[str, Any]:
        return list_skills()

    @router.get("/mcp/skills/manifest", summary="MCP skills digest manifest")
    async def skills_manifest() -> Dict[str, Any]:
        return manifest_document()

    @router.get("/mcp/skills/{name}", summary="Read one MCP skill")
    async def skill_detail(name: str):
        if name not in _SKILLS:
            return JSONResponse(
                status_code=404,
                content={"error": "unknown_skill", "available": sorted(_SKILLS)},
            )
        return get_skill({"name": name})

    @router.get("/mcp/skills/{name}/SKILL.md",
                summary="Read one MCP skill as markdown",
                response_class=PlainTextResponse)
    async def skill_markdown(name: str):
        if name not in _SKILLS:
            return JSONResponse(
                status_code=404,
                content={"error": "unknown_skill", "available": sorted(_SKILLS)},
            )
        content = _SKILLS[name]["content"]
        return PlainTextResponse(
            content,
            media_type="text/markdown; charset=utf-8",
            headers={"ETag": f'"{manifest(content)}"'},
        )

    return router
