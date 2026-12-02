"""The standard 100-query benchmark set.

These are ordinary research questions, not tuned demos. ``expect`` is a domain
that should appear in the top results when the web is reachable; it is used for
an accuracy signal, not as a pass/fail gate (search ranking is not deterministic
and engines change).
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

# (id, query, expected domain or "")
_RAW: List[Tuple[int, str, str]] = [
    (1, "what is the capital of Australia", "britannica.com"),
    (2, "python asyncio gather vs wait", "docs.python.org"),
    (3, "fastapi background tasks documentation", "fastapi.tiangolo.com"),
    (4, "sqlite WAL mode concurrency", "sqlite.org"),
    (5, "postgresql vs sqlite for small applications", "postgresql.org"),
    (6, "how does a vector database work", "pinecone.io"),
    (7, "BM25 ranking algorithm explained", "wikipedia.org"),
    (8, "reciprocal rank fusion formula", "acm.org"),
    (9, "what is retrieval augmented generation", "arxiv.org"),
    (10, "how to evaluate a RAG pipeline", "arxiv.org"),
    (11, "OpenAI API pricing", "openai.com"),
    (12, "Anthropic Claude model comparison", "anthropic.com"),
    (13, "Ollama run models locally", "ollama.com"),
    (14, "MCP specification 2026", "modelcontextprotocol.io"),
    (15, "Claude Code MCP server setup", "docs.anthropic.com"),
    (16, "OpenCode documentation", "opencode.ai"),
    (17, "Cursor rules for Python projects", "cursor.com"),
    (18, "GitHub Actions matrix build", "docs.github.com"),
    (19, "Docker multi-stage build Python", "docs.docker.com"),
    (20, "Alpine Linux musl vs glibc", "alpinelinux.org"),
    (21, "Kubernetes readiness probe vs liveness probe", "kubernetes.io"),
    (22, "Helm chart values override", "helm.sh"),
    (23, "nginx reverse proxy websocket", "nginx.org"),
    (24, "Caddy automatic HTTPS", "caddyserver.com"),
    (25, "Cloudflare tunnel self hosted", "developers.cloudflare.com"),
    (26, "Let's Encrypt rate limits", "letsencrypt.org"),
    (27, "OAuth 2.1 authorization code PKCE", "oauth.net"),
    (28, "JWT best practices 2026", "datatracker.ietf.org"),
    (29, "OWASP API security top 10", "owasp.org"),
    (30, "GDPR data minimisation principle", "gdpr.eu"),
    (31, "robots.txt crawl delay", "developers.google.com"),
    (32, "web scraping legal precedent", "eff.org"),
    (33, "HTTP 429 retry after header", "developer.mozilla.org"),
    (34, "curl impersonate TLS fingerprint", "github.com"),
    (35, "Playwright headless detection", "playwright.dev"),
    (36, "Camoufox browser automation", "camoufox.com"),
    (37, "Selenium vs Playwright performance", "playwright.dev"),
    (38, "CSS selector nth child", "developer.mozilla.org"),
    (39, "XPath contains text", "w3schools.com"),
    (40, "HTML parsing selectolax", "github.com"),
    (41, "BeautifulSoup vs lxml speed", "crummy.com"),
    (42, "Python httpx async client timeout", "www.python-httpx.org"),
    (43, "aiohttp connection pool limit", "docs.aiohttp.org"),
    (44, "asyncio semaphore pattern", "docs.python.org"),
    (45, "Python 3.13 free threading", "docs.python.org"),
    (46, "Python 3.12 performance changes", "docs.python.org"),
    (47, "ruff linter rules", "docs.astral.sh"),
    (48, "mypy strict mode", "mypy.readthedocs.io"),
    (49, "pytest asyncio mode auto", "pytest-asyncio.readthedocs.io"),
    (50, "hypothesis property based testing", "hypothesis.readthedocs.io"),
    (51, "SQLite FTS5 ranking", "sqlite.org"),
    (52, "SQLite vector extension", "github.com"),
    (53, "ONNX runtime Python inference", "onnxruntime.ai"),
    (54, "sentence transformers all-MiniLM-L6-v2", "huggingface.co"),
    (55, "cosine similarity vs dot product", "pytorch.org"),
    (56, "Bayesian updating explained", "wikipedia.org"),
    (57, "beta distribution confidence interval", "wikipedia.org"),
    (58, "Wilson score interval", "wikipedia.org"),
    (59, "statistical significance p-value", "nature.com"),
    (60, "A/B test sample size calculator", "evanmiller.org"),
    (61, "best programming language 2026", "stackoverflow.com"),
    (62, "Rust vs Go for web services", "rust-lang.org"),
    (63, "WebAssembly server side", "webassembly.org"),
    (64, "gRPC vs REST performance", "grpc.io"),
    (65, "GraphQL federation", "apollographql.com"),
    (66, "OpenAPI 3.1 schema", "spec.openapis.org"),
    (67, "JSON Schema validation", "json-schema.org"),
    (68, "HTTP/3 QUIC explained", "cloudflare.com"),
    (69, "TLS 1.3 handshake", "cloudflare.com"),
    (70, "DNS over HTTPS", "developers.cloudflare.com"),
    (71, "BGP hijacking incident", "bgpmon.net"),
    (72, "Linux OOM killer", "kernel.org"),
    (73, "systemd service restart policy", "freedesktop.org"),
    (74, "Windows Subsystem for Linux", "learn.microsoft.com"),
    (75, "macOS Homebrew services", "brew.sh"),
    (76, "Git rebase vs merge", "git-scm.com"),
    (77, "Git worktree workflow", "git-scm.com"),
    (78, "semantic versioning rules", "semver.org"),
    (79, "keep a changelog format", "keepachangelog.com"),
    (80, "conventional commits", "conventionalcommits.org"),
    (81, "MIT license text", "opensource.org"),
    (82, "Apache 2.0 patent grant", "apache.org"),
    (83, "open source business model", "opensource.com"),
    (84, "self-hosted search engine comparison", "github.com"),
    (85, "SerpAPI alternatives", "serpapi.com"),
    (86, "Firecrawl pricing", "firecrawl.dev"),
    (87, "Crawl4AI documentation", "crawl4ai.com"),
    (88, "Tavily search API", "tavily.com"),
    (89, "Brave Search API", "brave.com"),
    (90, "DuckDuckGo HTML endpoint", "duckduckgo.com"),
    (91, "Bing search API retirement", "microsoft.com"),
    (92, "Google Programmable Search JSON API", "developers.google.com"),
    (93, "Yandex search API", "yandex.com"),
    (94, "Baidu search API", "baidu.com"),
    (95, "Reddit API terms", "reddit.com"),
    (96, "X API pricing", "x.com"),
    (97, "LinkedIn scraping policy", "linkedin.com"),
    (98, "YouTube Data API quota", "developers.google.com"),
    (99, "Hacker News Algolia API", "hn.algolia.com"),
    (100, "Wikipedia REST API", "wikipedia.org"),
]


def standard_queries(limit: Optional[int] = None) -> List[Dict[str, str]]:
    """Return the standard query set as dictionaries."""
    rows = [
        {"id": str(qid), "q": query, "expect": expect}
        for qid, query, expect in _RAW
    ]
    if limit is not None:
        rows = rows[: max(0, int(limit))]
    return rows


__all__ = ["standard_queries"]
