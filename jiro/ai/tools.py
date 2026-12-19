"""Pre-built tool schemas for LLM agents (PRD §6.5).

* OpenAI / OpenRouter / Ollama — function-calling ``tools`` payloads.
* Anthropic — ``tools`` payloads.
* Gemini — ``function_declarations`` payloads.
* LangChain-style ``Tool`` and LlamaIndex-style ``ToolSpec`` wrappers
  (duck-typed, no framework dependency).
"""

from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, Optional

ENGINE_ENUM = ["google", "bing", "duckduckgo", "brave", "youtube", "amazon", "ebay",
               "yandex", "baidu"]

# Curated MCP tool profiles (0.6.3). "full" exposes every tool; "minimal" keeps
# the small verified-answer surface for agents that pay per tool schema token.
MCP_PROFILES = ("full", "minimal")
MCP_MINIMAL_TOOLS = (
    "search", "get_context", "scrape", "ask", "verify", "collections",
)


def resolve_mcp_profile(profile: Optional[str] = None) -> str:
    """Return the active MCP profile from an explicit value or env var."""
    raw = profile if profile is not None else os.environ.get("JIRO_MCP_PROFILE", "full")
    value = str(raw or "full").strip().lower()
    return value if value in MCP_PROFILES else "full"


def filter_mcp_tools(tools: List[Dict[str, Any]],
                     profile: Optional[str] = None) -> List[Dict[str, Any]]:
    if resolve_mcp_profile(profile) == "minimal":
        return [tool for tool in tools if tool.get("name") in MCP_MINIMAL_TOOLS]
    return tools

JIRO_SEARCH_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "q": {"type": "string", "description": "Search query"},
        "engine": {"type": "string", "enum": ENGINE_ENUM, "default": "google"},
        "type": {"type": "string", "enum": ["web", "images", "news", "videos",
                                             "shopping", "places"], "default": "web"},
        "num": {"type": "integer", "minimum": 1, "maximum": 100, "default": 10},
        "language": {"type": "string", "default": "en"},
        "location": {"type": "string", "default": "us"},
        "time_range": {"type": "string",
                       "enum": ["any", "day", "week", "month", "year"], "default": "any"},
    },
    "required": ["q"],
}

JIRO_SCRAPE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "url": {"type": "string", "format": "uri", "description": "URL to scrape"},
        "format": {"type": "string", "enum": ["markdown", "text", "html", "json"],
                   "default": "markdown"},
        "include_metadata": {"type": "boolean", "default": True},
    },
    "required": ["url"],
}

JIRO_AI_SEARCH_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Natural-language research question"},
        "max_sources": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
    },
    "required": ["query"],
}

JIRO_ASK_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Question to answer with receipts"},
        "scope": {"type": "string", "enum": ["web", "collection", "both"],
                  "default": "web",
                  "description": "Search the web, private collections, or both"},
        "max_sources": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
        "collection_ids": {"type": "array", "items": {"type": "string"},
                           "description": "Restrict private retrieval to these collection ids"},
    },
    "required": ["query"],
}

JIRO_VERIFY_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "claim": {"type": "string",
                  "description": "A free-standing claim to verify against fresh retrieval"},
        "packet_id": {"type": "string", "description": "A stored evidence packet to re-verify"},
        "claim_id": {"type": "string",
                     "description": "One claim inside packet_id to re-verify"},
        "scope": {"type": "string", "enum": ["web", "collection", "both"],
                  "default": "web"},
        "max_sources": {"type": "integer", "minimum": 1, "maximum": 10, "default": 4},
        "collection_ids": {"type": "array", "items": {"type": "string"},
                           "description": "Restrict private retrieval to these collection ids"},
    },
}

JIRO_COLLECTIONS_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string",
                   "enum": ["list", "create", "ingest_text", "ingest_file",
                            "ingest_url", "search", "documents", "delete_document",
                            "delete"],
                   "default": "list"},
        "collection_id": {"type": "string", "description": "Target collection id"},
        "name": {"type": "string", "description": "Collection name (action=create)"},
        "description": {"type": "string"},
        "query": {"type": "string", "description": "Search query (action=search)"},
        "text": {"type": "string"},
        "path": {"type": "string",
                 "description": "File under a registered root, or root://alias/rel"},
        "url": {"type": "string"},
        "title": {"type": "string"},
        "document_id": {"type": "string"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
    },
    "required": ["action"],
}

SOCIAL_SCRAPE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "url": {"type": "string", "format": "uri",
                "description": "Social media URL (e.g. https://twitter.com/user/status/123)"},
        "platform": {"type": "string",
                     "enum": ["twitter", "reddit", "youtube", "bluesky", "threads",
                              "instagram", "tiktok", "linkedin", "facebook", "telegram",
                              "pinterest", "hackernews"],
                     "description": "Force a specific platform (auto-detected from URL if omitted)"},
        "format": {"type": "string", "enum": ["json", "markdown", "text"],
                   "default": "json", "description": "Output format"},
    },
    "required": ["url"],
}

SOCIAL_SEARCH_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Search query"},
        "platforms": {"type": "array", "items": {"type": "string"},
                      "default": ["twitter", "reddit", "youtube"],
                      "description": "Platforms to search (e.g. twitter, reddit, youtube, tiktok, instagram)"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 10},
    },
    "required": ["query"],
}

SOCIAL_BATCH_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "urls": {"type": "array", "items": {"type": "string", "format": "uri"},
                 "description": "List of social media URLs (max 10)"},
        "parallel": {"type": "boolean", "default": True,
                     "description": "Scrape URLs in parallel (faster) or sequentially (safer)"},
    },
    "required": ["urls"],
}

SMART_SEARCH_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Natural-language search query or research question"},
        "type": {"type": "string", "enum": ["web", "images", "news", "videos", "shopping"], "default": "web"},
        "max_results": {"type": "integer", "minimum": 1, "maximum": 100, "default": 10},
        "schema": {"type": "object", "description": "Optional JSON Schema for structured extraction"},
    },
    "required": ["query"],
}


def openai_tools(include_ai: bool = True) -> List[Dict[str, Any]]:
    tools = [
        {"type": "function", "function": {"name": "jiro_search",
                                          "description": "Search the web and return "
                                                         "structured SERP results.",
                                          "parameters": JIRO_SEARCH_SCHEMA}},
        {"type": "function", "function": {"name": "jiro_scrape",
                                          "description": "Scrape a URL and extract its "
                                                         "readable content as markdown.",
                                          "parameters": JIRO_SCRAPE_SCHEMA}},
    ]
    if include_ai:
        tools.append({"type": "function",
                      "function": {"name": "jiro_ai_search",
                                   "description": "Answer a research question with "
                                                  "citations by searching and reading pages.",
                                   "parameters": JIRO_AI_SEARCH_SCHEMA}})
    return tools


def anthropic_tools(include_ai: bool = True) -> List[Dict[str, Any]]:
    tools = [
        {"name": "jiro_search", "description": "Search the web and return structured "
                                               "SERP results.",
         "input_schema": JIRO_SEARCH_SCHEMA},
        {"name": "jiro_scrape", "description": "Scrape a URL and extract its readable "
                                               "content as markdown.",
         "input_schema": JIRO_SCRAPE_SCHEMA},
    ]
    if include_ai:
        tools.append({"name": "jiro_ai_search",
                      "description": "Answer a research question with citations by "
                                     "searching and reading pages.",
                      "input_schema": JIRO_AI_SEARCH_SCHEMA})
    return tools


def gemini_tools(include_ai: bool = True) -> List[Dict[str, Any]]:
    tools = [
        {"function_declarations": [
            {"name": "jiro_search", "description": "Search the web and return structured "
                                                   "SERP results.",
             "parameters": JIRO_SEARCH_SCHEMA},
            {"name": "jiro_scrape", "description": "Scrape a URL and extract readable "
                                                   "content as markdown.",
             "parameters": JIRO_SCRAPE_SCHEMA},
        ]}
    ]
    if include_ai:
        tools[0]["function_declarations"].append(
            {"name": "jiro_ai_search",
             "description": "Answer a research question with citations.",
             "parameters": JIRO_AI_SEARCH_SCHEMA}
        )
    return tools


SOCIAL_SCRAPE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "url": {"type": "string", "format": "uri",
                "description": "Social media URL (e.g. https://twitter.com/user/status/123)"},
        "platform": {"type": "string",
                     "enum": ["twitter", "reddit", "youtube", "bluesky", "threads",
                              "instagram", "tiktok", "linkedin", "facebook", "telegram",
                              "pinterest", "hackernews"],
                     "description": "Force a specific platform (auto-detected from URL if omitted)"},
        "format": {"type": "string", "enum": ["json", "markdown", "text"],
                   "default": "json", "description": "Output format"},
    },
    "required": ["url"],
}

SOCIAL_SEARCH_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Search query"},
        "platforms": {"type": "array", "items": {"type": "string"},
                      "default": ["twitter", "reddit", "youtube"],
                      "description": "Platforms to search (e.g. twitter, reddit, youtube, tiktok, instagram)"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 10},
    },
    "required": ["query"],
}

SOCIAL_BATCH_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "urls": {"type": "array", "items": {"type": "string", "format": "uri"},
                 "description": "List of social media URLs (max 10)"},
        "parallel": {"type": "boolean", "default": True,
                     "description": "Scrape URLs in parallel (faster) or sequentially (safer)"},
    },
    "required": ["urls"],
}

SMART_SEARCH_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Natural-language search query or research question"},
        "type": {"type": "string", "enum": ["web", "images", "news", "videos", "shopping"], "default": "web"},
        "max_results": {"type": "integer", "minimum": 1, "maximum": 100, "default": 10},
        "schema": {"type": "object", "description": "Optional JSON Schema for structured extraction"},
    },
    "required": ["query"],
}


def mcp_tools(profile: Optional[str] = None) -> List[Dict[str, Any]]:
    """MCP-style tool descriptors with rich schemas for Claude Codex, Hermes, Kimi, OpenCode, Manus.

    ``profile`` (or ``JIRO_MCP_PROFILE``) selects "full" or "minimal".
    """
    tools = [
        {"name": "search",
         "description": "Web search across 9 engines (Google, Bing, Brave, DuckDuckGo, YouTube, Amazon, eBay, Yandex, Baidu). "
                        "Returns structured SERP results with titles, URLs, snippets, and metadata. "
                        "Use for general web research, news, images, videos, shopping, or places. "
                        "Example: engine=google, type=web, num=10.",
         "inputSchema": JIRO_SEARCH_SCHEMA},
        {"name": "get_context",
         "description": "Search the web and return one ready-to-use context block sized to a token budget, "
                        "with numbered sources and URLs. Reads the top pages when fetch_pages is true. "
                        "Use this instead of search + scrape when you want text to paste into a prompt, "
                        "or when you need to bound how many tokens the web costs. "
                        "Example: query='EU AI Act obligations for deployers', token_budget=3000, fresh_days=90.",
         "inputSchema": {"type": "object", "properties": {
             "query": {"type": "string", "description": "Search query or question",
                       "minLength": 1, "maxLength": 500},
             "token_budget": {"type": "integer", "minimum": 200, "maximum": 100000,
                              "default": 4000,
                              "description": "Maximum tokens for the assembled context"},
             "max_sources": {"type": "integer", "minimum": 1, "maximum": 20, "default": 8},
             "engine": {"type": "string", "default": "auto",
                        "description": "auto, google, bing, brave, duckduckgo, ..."},
             "type": {"type": "string",
                      "enum": ["web", "news", "images", "videos", "shopping", "places"],
                      "default": "web"},
             "fetch_pages": {"type": "boolean", "default": True,
                             "description": "Read result pages; false uses snippets only"},
             "max_fetch": {"type": "integer", "minimum": 0, "maximum": 10, "default": 5},
             "fresh_days": {"type": "integer", "minimum": 1, "maximum": 3650,
                            "description": "Keep only results dated within this window"},
             "include_domains": {"type": "array", "items": {"type": "string"},
                                 "description": "Only keep results from these domains"},
             "exclude_domains": {"type": "array", "items": {"type": "string"},
                                 "description": "Drop results from these domains"},
             "start_date": {"type": "string", "description": "YYYY-MM-DD"},
             "end_date": {"type": "string", "description": "YYYY-MM-DD"},
         }, "required": ["query"]}},
        {"name": "scrape",
         "description": "Scrape any URL and extract readable content as markdown, text, HTML, or JSON. "
                        "Returns page title, main content, metadata, links, and images. "
                        "Automatically handles JavaScript rendering when needed. "
                        "Example: url=https://example.com/article, format=markdown.",
         "inputSchema": JIRO_SCRAPE_SCHEMA},
        {"name": "ai_search",
         "description": "Answer a research question by searching the web, reading multiple sources, "
                        "and synthesizing a comprehensive answer with citations. "
                        "Use for deep research, fact-checking, or complex questions requiring multiple sources. "
                        "Example: query='latest advances in quantum computing', max_sources=8.",
         "inputSchema": JIRO_AI_SEARCH_SCHEMA},
        {"name": "search_hybrid",
         "description": "Hybrid search combining keyword, semantic, and freshness signals for enhanced relevance. "
                        "Better than plain search for ambiguous or time-sensitive queries. "
                        "Example: query='best laptop 2025', max_results=20.",
         "inputSchema": {"type": "object", "properties": {
             "query": {"type": "string", "description": "Search query"},
             "type": {"type": "string", "enum": ["web", "images", "news", "videos", "shopping"], "default": "web"},
             "engine": {"type": "string", "description": "Primary engine (google, bing, brave, etc.)"},
             "max_results": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
         }, "required": ["query"]}},
        {"name": "search_structured",
         "description": "Extract structured data from search results using a JSON Schema. "
                        "Returns data conforming exactly to the provided schema. "
                        "Use for product research, competitor analysis, or any structured extraction task. "
                        "Example: schema={\"name\": \"\", \"price\": {\"type\": \"number\"}, \"rating\": {}}.",
         "inputSchema": {"type": "object", "properties": {
             "query": {"type": "string", "description": "Search query"},
             "schema": {"type": "object", "description": "JSON Schema for desired output structure"},
         }, "required": ["query", "schema"]}},
        {"name": "social_scrape",
         "description": "Scrape a social media post or profile from any supported platform. "
                        "Auto-detects platform from URL. Returns normalized data including author, content, engagement, and media. "
                        "Supports: Twitter/X, Reddit, YouTube, Bluesky, Threads, Instagram, TikTok, LinkedIn, Facebook, Telegram, Pinterest, Hacker News. "
                        "Example: url=https://twitter.com/user/status/123 or url=https://reddit.com/r/python/comments/abc.",
         "inputSchema": SOCIAL_SCRAPE_SCHEMA},
        {"name": "social_search",
         "description": "Search for posts across multiple social platforms simultaneously. "
                        "Returns normalized results ranked by relevance and engagement. "
                        "Use for social listening, trend tracking, or finding discussions about a topic. "
                        "Example: query='AI regulation', platforms=['twitter', 'reddit', 'youtube'], limit=10.",
         "inputSchema": SOCIAL_SEARCH_SCHEMA},
        {"name": "social_batch",
         "description": "Batch scrape multiple social media URLs in parallel (up to 10). "
                        "Returns per-URL results with status, data, or errors. "
                        "Use for bulk data collection, monitoring, or archiving. "
                        "Example: urls=['https://twitter.com/user/status/1', 'https://reddit.com/r/tech/comments/2'].",
         "inputSchema": SOCIAL_BATCH_SCHEMA},
        {"name": "smart_search",
         "description": "Intelligent search with automatic intent detection and routing. "
                        "Classifies the query intent (web, social, structured, images, news, videos) and "
                        "automatically routes to the best handler. "
                        "Use when you're unsure which search type to use — the agent decides. "
                        "Example: query='compare iPhone 15 vs Samsung S24'.",
         "inputSchema": SMART_SEARCH_SCHEMA},
        {"name": "smart_classify",
         "description": "Classify the intent of a search query without executing it. "
                        "Returns intent category, target handler, confidence score, and suggested schema. "
                        "Use to understand what type of search a query needs before executing. "
                        "Example: query='latest AI research papers'.",
         "inputSchema": {"type": "object", "properties": {
             "query": {"type": "string", "description": "Search query to classify"},
         }, "required": ["query"]}},
        {"name": "compare_engines",
         "description": "Compare search results across multiple engines side by side. "
                        "Returns result counts, first results, and engine-specific metadata. "
                        "Use to find which engine is best for a particular query type. "
                        "Example: query='python tutorials', engines=['google', 'bing', 'brave'].",
         "inputSchema": {"type": "object", "properties": {
             "query": {"type": "string", "description": "Search query"},
             "engines": {"type": "array", "items": {"type": "string"},
                         "default": ["google", "bing", "brave"],
                         "description": "Engines to compare (google, bing, brave, duckduckgo, etc.)"},
         }, "required": ["query"]}},
        {"name": "monitor_status",
         "description": "Get comprehensive server status including engine health, cache stats, social platform status, and MCP tool count. "
                        "Use to diagnose issues or check system health before a long operation. "
                        "Example: no arguments needed.",
         "inputSchema": {"type": "object", "properties": {}}},
        {"name": "health_check",
         "description": "Quick health check for all services and dependencies. "
                        "Returns overall status and per-service health details. "
                        "Use as a fast connectivity test. "
                        "Example: no arguments needed.",
         "inputSchema": {"type": "object", "properties": {
             "timeout": {"type": "integer", "description": "Timeout in seconds", "default": 5},
         }}},
        {"name": "cache_stats",
         "description": "Get cache hit/miss statistics, TTL, and configuration. "
                        "Use to understand caching behavior and debug stale results. "
                        "Example: no arguments needed.",
         "inputSchema": {"type": "object", "properties": {}}},
        {"name": "task_submit",
         "description": "Submit a durable background task. The task is persisted "
                        "before it is accepted, so it survives a restart. Returns "
                        "the task id immediately; use task_status to check on it. "
                        "Supported types: ai_search (query), ai_agent (goal), "
                        "batch_scrape (urls). Example: "
                        "{'type': 'ai_search', 'payload': {'query': 'x'}}.",
         "inputSchema": {"type": "object", "properties": {
             "type": {"type": "string",
                      "description": "ai_search | ai_agent | batch_scrape"},
             "payload": {"type": "object",
                         "description": "Task input, validated against the type's schema"},
             "idempotency_key": {"type": "string",
                                 "description": "Repeat key returns the same task"},
             "max_attempts": {"type": "integer", "description": "1-10",
                              "minimum": 1, "maximum": 10},
             "timeout": {"type": "integer", "description": "Attempt timeout seconds",
                          "minimum": 1}},
             "required": ["type", "payload"]}},
        {"name": "task_status",
         "description": "Check a durable task's state (queued, running, retry_wait, "
                        "succeeded, failed, cancelled) and its result if finished. "
                        "Example: {'task_id': 'task_abc123'}.",
         "inputSchema": {"type": "object", "properties": {
             "task_id": {"type": "string", "description": "Task id from task_submit"},
             "include_result": {"type": "boolean", "default": True}},
             "required": ["task_id"]}},
        {"name": "task_cancel",
         "description": "Cancel a durable task. Queued tasks stop immediately. A "
                        "running task is asked to stop; it reports 'running' with "
                        "cancel_requested until its work actually finishes. "
                        "Example: {'task_id': 'task_abc123'}.",
         "inputSchema": {"type": "object", "properties": {
             "task_id": {"type": "string", "description": "Task id from task_submit"}},
             "required": ["task_id"]}},
        {"name": "research_thread",
         "description": "Create, inspect and steer a persistent research thread. "
                        "A thread plans sub-queries, runs them in parallel, reads "
                        "the sources, and synthesises a cited answer. It survives "
                        "a restart and can be steered while it runs. Creation "
                        "returns both a threadId and a taskId; poll the taskId "
                        "with tasks/get or task_status and cancel it with "
                        "tasks/cancel. Example: "
                        "{'action': 'create', 'question': 'Research top 5 competitors'}.",
         "inputSchema": {"type": "object", "properties": {
             "action": {"type": "string",
                        "enum": ["create", "status", "steer", "result", "pause",
                                 "resume", "cancel", "list"],
                        "default": "create"},
             "question": {"type": "string", "minLength": 1, "maxLength": 2000,
                          "description": "The research question (create)"},
             "thread_id": {"type": "string",
                           "description": "Thread id (every action except create/list)"},
             "instruction": {"type": "string", "maxLength": 8000,
                             "description": "Mid-flight instruction (steer)"},
             "steering_action": {"type": "string",
                                 "enum": ["auto", "add_source", "add_query",
                                          "narrow", "stop", "pause", "cancel", "note"],
                                 "description": "Optional explicit intent (steer)"},
             "token_budget": {"type": "integer", "minimum": 1000,
                              "maximum": 1000000,
                              "description": "Answer token ceiling (create)"},
             "limit": {"type": "integer", "minimum": 1, "maximum": 200,
                       "default": 50, "description": "Page size (list)"}},
             "required": ["action"]}},
        {"name": "list_engines",
         "description": "List all available search engines with supported types (web, images, news, videos, shopping, places) and capabilities. "
                        "Use to discover what search types each engine supports. "
                        "Example: no arguments needed.",
         "inputSchema": {"type": "object", "properties": {}}},
        {"name": "list_social_platforms",
         "description": "List all supported social media platforms with their capabilities (scrape, search, profile, timeline, etc.) and base URLs. "
                        "Use to discover what social platforms and actions are available. "
                        "Example: no arguments needed.",
         "inputSchema": {"type": "object", "properties": {}}},
        {"name": "search_graph",
         "description": "Run a budgeted query graph: concurrent search, optional page fetch, "
                        "merge, and a cited evidence packet under a hard deadline. "
                        "Use this instead of multiple separate search calls for multi-source research. "
                        "Returns results, a packet with claims/sources, gaps, timings, and budget usage. "
                        "Example: query='latest AI regulation in the EU', max_tokens=1200, fetch_top=3.",
         "inputSchema": {"type": "object", "properties": {
             "query": {"type": "string", "description": "Research goal or question",
                       "minLength": 1, "maxLength": 500},
             "engine": {"type": "string", "default": "auto",
                        "description": "Primary engine or 'auto'"},
             "num": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5,
                     "description": "Results per search node"},
             "max_tokens": {"type": "integer", "minimum": 64, "maximum": 32000,
                            "default": 1200, "description": "Evidence packet token budget"},
             "deadline_ms": {"type": "integer", "minimum": 100, "maximum": 60000,
                             "default": 2500, "description": "Hard wall-clock deadline"},
             "fetch_top": {"type": "integer", "minimum": 0, "maximum": 10, "default": 0,
                           "description": "Fetch and extract the top N result pages"},
             "intent": {"type": "string",
                        "description": "Optional plan override: fact_lookup, news_check, comparison, entity_profile, howto, social_signal, scrape"},
         }, "required": ["query"]}},
        {"name": "plan_search",
         "description": "Dry-run a query graph without network calls. Returns the validated graph, "
                        "cost estimate, rationale, and a cheaper alternative. Use to inspect or "
                        "budget a research task before running it.",
         "inputSchema": {"type": "object", "properties": {
             "query": {"type": "string", "description": "Research goal or question",
                       "minLength": 1, "maxLength": 500},
             "num": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5},
             "max_tokens": {"type": "integer", "minimum": 64, "maximum": 32000,
                            "default": 1200},
             "deadline_ms": {"type": "integer", "minimum": 100, "maximum": 60000,
                             "default": 2500},
             "fetch_top": {"type": "integer", "minimum": 0, "maximum": 10, "default": 0},
             "intent": {"type": "string"},
         }, "required": ["query"]}},
        {"name": "web_query",
         "description": "Query the web like a database with a restricted SQL dialect. "
                        "SELECT facts, sources, confidence FROM web WHERE topic = '...' "
                        "AND freshness < 7d AND trust > 0.8 AND domain NOT IN (...) "
                        "ORDER BY relevance DESC LIMIT 10. Runs the engine searches, "
                        "filters by date, domain and the trust graph, and returns "
                        "sentence-level facts where every fact carries the URL that "
                        "supports it plus a confidence score. Use this instead of a "
                        "search+scrape loop when the question is a filterable data query.",
         "inputSchema": {"type": "object", "properties": {
             "sql": {"type": "string",
                     "description": "SQL-like web query, e.g. SELECT facts, sources, confidence FROM web WHERE topic = '...' LIMIT 10",
                     "minLength": 1, "maxLength": 4000},
         }, "required": ["sql"]}},
        {"name": "session_handoff",
         "description": "Produce a structured handoff brief for another agent: the goal, the "
                        "evidence ids behind it, what is still open, contradictions found, "
                        "budget left, and the suggested next node. Use this instead of a "
                        "free-text summary when passing work to a planner, retriever, "
                        "verifier or writer agent, so the receiver gets ids it can resolve "
                        "rather than prose it has to re-derive. "
                        "Example: query='latest AI regulation in the EU', role='verifier'.",
         "inputSchema": {"type": "object", "properties": {
             "query": {"type": "string", "description": "Research goal being handed over",
                       "minLength": 1, "maxLength": 500},
             "role": {"type": "string",
                      "enum": ["planner", "retriever", "verifier", "writer", "observer"],
                      "default": "writer",
                      "description": "Role of the agent receiving the handoff"},
             "engine": {"type": "string", "default": "auto"},
             "num": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5},
             "max_tokens": {"type": "integer", "minimum": 64, "maximum": 32000,
                            "default": 1200},
             "deadline_ms": {"type": "integer", "minimum": 0, "maximum": 60000,
                             "default": 0,
                             "description": "0 derives the deadline from observed latency"},
             "fetch_top": {"type": "integer", "minimum": 0, "maximum": 10, "default": 0},
             "intent": {"type": "string"},
             "graph_id": {"type": "string",
                          "description": "Hand over an existing run instead of starting one"},
         }, "required": ["query"]}},
        {"name": "dashboard",
         "description": "Open Jiro's interactive MCP Apps dashboard: engine health, active "
                        "research threads, cache hit rate and the top trust scores. In hosts "
                        "that support MCP Apps the tool returns an HTML panel; everywhere else "
                        "it returns the same data as JSON. Use action='data' to refresh, "
                        "'kill_thread' with a thread_id, 'add_watch' with a URL, or "
                        "'run_benchmark' for an instantiation-latency check.",
         "inputSchema": {"type": "object", "properties": {
             "action": {"type": "string",
                        "enum": ["render", "data", "kill_thread", "add_watch",
                                 "run_benchmark"],
                        "default": "render",
                        "description": "render returns the panel; the other actions read or mutate"},
             "thread_id": {"type": "string",
                           "description": "Thread to cancel (action=kill_thread)"},
             "url": {"type": "string",
                     "description": "URL or topic to watch (action=add_watch)"},
             "kind": {"type": "string", "enum": ["url", "topic", "social"],
                      "description": "Watch kind; inferred from the target when omitted"},
             "interval_seconds": {"type": "integer", "minimum": 60, "maximum": 604800,
                                  "default": 3600},
         }}},
        {"name": "ask",
         "description": "Ask a question and get a verified answer with receipts: every claim "
                        "is marked verified, partial or unsupported and tied to an exact quote "
                        "span in a saved source snapshot, with the snapshot SHA-256, engine "
                        "requested vs served, and conflict flags. Refuses when evidence is "
                        "missing. Use scope='collection' or 'both' to include private "
                        "collections. Example: query='What changed in the EU AI Act?', scope='web'.",
         "inputSchema": JIRO_ASK_SCHEMA},
        {"name": "verify",
         "description": "Verify a claim or re-verify a stored evidence packet. With packet_id "
                        "re-checks every claim's quote span and snapshot hash against the local "
                        "store; with packet_id + claim_id re-checks one claim; with claim checks "
                        "a free-standing sentence against fresh retrieval. Appends to the "
                        "hash-chained provenance ledger.",
         "inputSchema": JIRO_VERIFY_SCHEMA},
        {"name": "collections",
         "description": "Manage private local collections and search them with SQLite FTS5 / "
                        "BM25. Actions: list, create, ingest_text, ingest_file (only files under "
                        "operator-registered roots, or root://alias/rel), ingest_url (SSRF + "
                        "robots checked), search, documents, delete_document, delete. "
                        "Example: action='search', query='renewal terms'.",
         "inputSchema": JIRO_COLLECTIONS_SCHEMA},
    ]
    return filter_mcp_tools(tools, profile)


class JiroTool:
    """Minimal LangChain-compatible Tool (duck-typed: name, description, func/run)."""

    def __init__(self, name: str, description: str, func: Callable[..., Any]) -> None:
        self.name = name
        self.description = description
        self.func = func

    def run(self, *args: Any, **kwargs: Any) -> Any:
        return self.func(*args, **kwargs)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self.run(*args, **kwargs)

    def to_langchain(self) -> "JiroTool":
        return self


def langchain_tools(search_fn: Callable[..., Any], scrape_fn: Callable[..., Any],
                    ai_fn: Optional[Callable[..., Any]] = None) -> List[JiroTool]:
    tools = [
        JiroTool("jiro_search", "Search the web and return structured SERP results.",
                 search_fn),
        JiroTool("jiro_scrape", "Scrape a URL and extract its readable content.", scrape_fn),
    ]
    if ai_fn is not None:
        tools.append(JiroTool("jiro_ai_search",
                              "Answer a research question with citations.", ai_fn))
    return tools


class ToolSpec:
    """LlamaIndex-compatible ToolSpec (duck-typed)."""

    spec_functions: List[str] = []

    def __init__(self, search_fn: Callable[..., Any], scrape_fn: Callable[..., Any],
                 ai_fn: Optional[Callable[..., Any]] = None) -> None:
        self._search_fn = search_fn
        self._scrape_fn = scrape_fn
        self._ai_fn = ai_fn
        self.spec_functions = ["jiro_search", "jiro_scrape"] + (["jiro_ai_search"] if ai_fn else [])

    def jiro_search(self, q: str, engine: str = "google", num: int = 10) -> Any:
        return self._search_fn(q=q, engine=engine, num=num)

    def jiro_scrape(self, url: str, format: str = "markdown") -> Any:
        return self._scrape_fn(url=url, format=format)

    def jiro_ai_search(self, query: str, max_sources: int = 5) -> Any:
        return self._ai_fn(query=query, max_sources=max_sources)  # type: ignore[misc]

    def to_tool_list(self) -> List[JiroTool]:
        tools = [JiroTool("jiro_search", "Search the web.", self.jiro_search),
                 JiroTool("jiro_scrape", "Scrape a URL.", self.jiro_scrape)]
        if self._ai_fn is not None:
            tools.append(JiroTool("jiro_ai_search", "Answer with citations.",
                                  self.jiro_ai_search))
        return tools
