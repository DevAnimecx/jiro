"""Static built-in engine metadata for lightweight CLI/status surfaces.

The full engine registry imports every parser (curl_cffi, selectolax, asyncio
and the HTTP client) to resolve classes. Listing what an engine supports does
not need any of that; this module is the single source of the descriptions,
base URLs and type tables re-exported by :mod:`jiro.scraping.engines`.
"""

from __future__ import annotations

from typing import Any, Dict, List

BUILTIN_ENGINE_NAMES = (
    "amazon", "baidu", "bing", "brave", "duckduckgo",
    "ebay", "google", "yandex", "youtube",
)

ENGINE_TYPES: Dict[str, List[str]] = {
    "google": ["web", "images", "news", "videos", "shopping", "places"],
    "bing": ["web", "images", "news"],
    "duckduckgo": ["web", "images"],
    "brave": ["web", "videos"],
    "youtube": ["videos"],
    "amazon": ["web", "shopping"],
    "ebay": ["web", "shopping"],
    "yandex": ["web"],
    "baidu": ["web"],
}

# Base URL for each engine's search path; paired with ENGINE_SEARCH_PATHS for
# robots.txt checks.
ENGINE_BASE_URLS: Dict[str, str] = {
    "google": "https://www.google.com",
    "bing": "https://www.bing.com",
    "duckduckgo": "https://duckduckgo.com",
    "brave": "https://search.brave.com",
    "youtube": "https://www.youtube.com",
    "amazon": "https://www.amazon.com",
    "ebay": "https://www.ebay.com",
    "yandex": "https://yandex.com",
    "baidu": "https://www.baidu.com",
}

ENGINE_DESCRIPTIONS: Dict[str, str] = {
    "google": "Google web search (may require proxies on datacenter IPs)",
    "bing": "Bing web search — most reliable for direct HTTP scraping (web/images/news/videos)",
    "duckduckgo": "DuckDuckGo (html/lite endpoints + vqd JSON API)",
    "brave": "Brave Search (web, videos)",
    "youtube": "YouTube video search — extracts video metadata, duration, channel, views",
    "amazon": "Amazon product search — extracts price, rating, reviews, ASIN, Prime badge",
    "ebay": "eBay product search — extracts price, condition, seller, shipping info",
    "yandex": "Yandex search — Russian/CIS market, web results with domain info",
    "baidu": "Baidu search — Chinese market, web results with source domains",
}


def engine_info() -> List[Dict[str, Any]]:
    """Built-in engine metadata, sorted by name, without importing parsers."""
    return [
        {
            "name": name,
            "types": list(ENGINE_TYPES.get(name, ["web"])),
            "description": ENGINE_DESCRIPTIONS.get(name, ""),
        }
        for name in sorted(BUILTIN_ENGINE_NAMES)
    ]
