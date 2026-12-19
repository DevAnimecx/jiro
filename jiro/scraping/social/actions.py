"""Transport-free social action dispatch.

Shared by the REST router and the one-shot CLI runtime so both run the same
platform/action logic without the CLI importing FastAPI.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from jiro.scraping.social.base import BaseSocialScraper


class SocialActionError(Exception):
    """Bad identifier or unsupported action (maps to HTTP 400)."""

    def __init__(self, detail: str, status_code: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


_POST_ACTIONS = {"post", "video", "pin", "message", "reel", "story", "shorts", "comment"}
_PROFILE_ACTIONS = {"profile", "channel", "user", "page"}
_COLLECTION_ACTIONS = {"tag", "hashtag", "playlist", "board", "subreddit"}


def normalize_post(post: Any) -> Dict[str, Any]:
    """Convert SocialPost (or an already-normalized dict) to dict."""
    if isinstance(post, dict):
        return post
    return post.to_dict()


def normalize_profile(profile: Any) -> Dict[str, Any]:
    """Convert SocialProfile (or an already-normalized dict) to dict."""
    if isinstance(profile, dict):
        return profile
    return {
        "platform": profile.platform,
        "type": getattr(profile, "type", "profile"),
        "url": profile.url,
        "data": profile.data,
        "scraped_at": profile.scraped_at,
    }


def _social_router():
    from jiro.scraping.social.router import router as social_router
    return social_router


def _clean_identifier(platform: str, raw: str) -> str:
    ident = (raw or "").strip()
    if not ident:
        return ""
    if ident.startswith(("http://", "https://")):
        ident = _social_router().extract_identifier(platform, ident) or ""
    ident = ident.split("?", 1)[0].strip().strip("/")
    if ident.startswith("@"):
        ident = ident[1:]
    return ident


def resolve_social_identifier(platform: str, url: str,
                              explicit: Optional[str] = None) -> str:
    """Best-effort identifier extraction with clean fallbacks."""
    if explicit:
        return _clean_identifier(platform, explicit)
    if not url:
        return ""
    ident = _social_router().extract_identifier(platform, url)
    if not ident:
        # Strip query/fragment and trailing slash before taking the last segment.
        path = url.split("?", 1)[0].split("#", 1)[0].rstrip("/")
        ident = path.split("/")[-1] if "/" in path else path
    return _clean_identifier(platform, ident or "")


async def execute_social_action(
    scraper: BaseSocialScraper,
    platform: str,
    url: str,
    action: str,
    identifier: Optional[str],
    limit: int,
) -> Dict[str, Any]:
    """Run one social action and return the normalized response dict."""
    if action in _POST_ACTIONS:
        result = await scraper.scrape_post(url)
        return normalize_post(result)

    if action in _PROFILE_ACTIONS:
        ident = resolve_social_identifier(platform, url, identifier)
        if not ident:
            raise SocialActionError("Could not extract profile identifier from URL")
        result = await scraper.scrape_profile(ident)
        return normalize_profile(result)

    if action == "company":
        ident = resolve_social_identifier(platform, url, identifier)
        if not ident:
            raise SocialActionError("Could not extract company identifier from URL")
        if not hasattr(scraper, "scrape_company"):
            raise SocialActionError(f"Unsupported action: {action}")
        result = await scraper.scrape_company(ident)
        return normalize_profile(result)

    if action == "timeline":
        ident = resolve_social_identifier(platform, url, identifier)
        if not ident:
            raise SocialActionError("Could not extract identifier from URL")
        result = await scraper.scrape_timeline(ident, limit=limit)
        return {
            "platform": platform,
            "type": "timeline",
            "url": url,
            "data": [normalize_post(p) for p in result],
        }

    if action in ("tag", "hashtag"):
        ident = resolve_social_identifier(platform, url, identifier)
        if not ident:
            raise SocialActionError(f"Could not extract {action} from URL")
        if not hasattr(scraper, "scrape_tag"):
            raise SocialActionError(f"Unsupported action: {action}")
        result = await scraper.scrape_tag(ident, limit=limit)
        return {
            "platform": platform,
            "type": "tag",
            "url": url,
            "data": [normalize_post(p) for p in result],
        }

    if action == "playlist":
        if not hasattr(scraper, "scrape_playlist"):
            raise SocialActionError(f"Unsupported action: {action}")
        ident = resolve_social_identifier(platform, url, identifier)
        result = await scraper.scrape_playlist(url or ident, limit=limit)
        return {
            "platform": platform,
            "type": "playlist",
            "url": url,
            "data": [normalize_post(p) for p in result],
        }

    if action == "subreddit":
        ident = resolve_social_identifier(platform, url, identifier)
        if not ident:
            raise SocialActionError("Could not extract subreddit from URL")
        if not hasattr(scraper, "scrape_subreddit"):
            raise SocialActionError(f"Unsupported action: {action}")
        result = await scraper.scrape_subreddit(ident, limit=limit)
        return {
            "platform": platform,
            "type": "subreddit",
            "url": url,
            "data": [normalize_post(p) for p in result],
        }

    if action == "board":
        ident = resolve_social_identifier(platform, url, identifier)
        if "/" in ident and hasattr(scraper, "scrape_board"):
            username, board = ident.split("/", 1)
            result = await scraper.scrape_board(username, board)
            return {
                "platform": platform,
                "type": "board",
                "url": url,
                "data": [normalize_post(p) for p in result],
            }
        raise SocialActionError(f"Unsupported action: {action}")

    raise SocialActionError(f"Unsupported action: {action}")
