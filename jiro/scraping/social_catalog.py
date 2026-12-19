"""Static capabilities for the twelve built-in social scrapers.

Importing :mod:`jiro.scraping.social` loads every scraper and its HTTP/parser
dependencies. Commands that only list platform capabilities should not pay
that cost; the dynamic registry remains the authority for live scraping and
the API, and a regression test pins this catalog to its output.
"""

from __future__ import annotations

from typing import Any, Dict, List

SOCIAL_PLATFORMS: List[Dict[str, Any]] = [
    {"platform": "reddit", "url_patterns": ["reddit.com", "old.reddit.com", "www.reddit.com", "redd.it"], "supported_actions": ["post", "profile", "subreddit", "search", "comments", "user_history"], "requires_auth": False, "rate_limit_rpm": 60},
    {"platform": "hackernews", "url_patterns": ["news.ycombinator.com", "hackernews.com"], "supported_actions": ["post", "profile", "story", "comment", "top", "new", "best", "ask", "show", "job"], "requires_auth": False, "rate_limit_rpm": 100},
    {"platform": "youtube", "url_patterns": ["youtube.com", "youtu.be", "youtube-nocookie.com", "ytimg.com"], "supported_actions": ["video", "channel", "playlist", "shorts", "search", "comments", "subtitles"], "requires_auth": False, "rate_limit_rpm": 60},
    {"platform": "bluesky", "url_patterns": ["bsky.app", "bluesky.app"], "supported_actions": ["post", "profile", "feed", "search", "thread"], "requires_auth": False, "rate_limit_rpm": 100},
    {"platform": "twitter", "url_patterns": ["twitter.com", "x.com", "t.co", "fxtwitter.com", "vxtwitter.com", "nitter.net", "nitter.it"], "supported_actions": ["post", "profile", "timeline", "search", "list", "space", "comments"], "requires_auth": True, "rate_limit_rpm": 30},
    {"platform": "threads", "url_patterns": ["threads.net"], "supported_actions": ["post", "profile", "replies", "search", "timeline"], "requires_auth": False, "rate_limit_rpm": 60},
    {"platform": "instagram", "url_patterns": ["instagram.com", "instagr.am"], "supported_actions": ["post", "profile", "reel", "story", "tag", "highlights", "comments", "search"], "requires_auth": True, "rate_limit_rpm": 30},
    {"platform": "tiktok", "url_patterns": ["tiktok.com", "vm.tiktok.com", "vt.tiktok.com"], "supported_actions": ["video", "profile", "hashtag", "search", "trending", "comments"], "requires_auth": False, "rate_limit_rpm": 60},
    {"platform": "linkedin", "url_patterns": ["linkedin.com"], "supported_actions": ["profile", "post", "company", "job", "search", "timeline"], "requires_auth": False, "rate_limit_rpm": 20},
    {"platform": "facebook", "url_patterns": ["facebook.com", "fb.com", "fb.watch"], "supported_actions": ["post", "profile", "page", "group", "video", "photo", "search", "timeline"], "requires_auth": True, "rate_limit_rpm": 20},
    {"platform": "telegram", "url_patterns": ["t.me", "telegram.me", "telegram.org"], "supported_actions": ["channel", "post", "message", "search", "timeline"], "requires_auth": False, "rate_limit_rpm": 100},
    {"platform": "pinterest", "url_patterns": ["pinterest.com", "pin.it"], "supported_actions": ["pin", "profile", "board", "search"], "requires_auth": False, "rate_limit_rpm": 60},
]


def social_platforms() -> List[Dict[str, Any]]:
    """Return fresh copies of the built-in social platform capability rows."""
    return [
        {
            **row,
            "url_patterns": list(row["url_patterns"]),
            "supported_actions": list(row["supported_actions"]),
        }
        for row in SOCIAL_PLATFORMS
    ]
