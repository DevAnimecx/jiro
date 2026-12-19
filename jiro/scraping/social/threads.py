"""Threads scraper using public GraphQL endpoints."""

from __future__ import annotations

import html as _html
import json
import re
from typing import Any, Dict, Iterator, List, Optional
from urllib.parse import quote

from jiro.scraping.social.base import BaseSocialScraper, RateLimitError, SocialPost, SocialProfile, registry
from jiro.scraping.social.normalizer import build_post, build_profile
from jiro.log import get_logger

log = get_logger("jiro.scraping.social.threads")


class ThreadsScraper(BaseSocialScraper):
    """Threads scraper using public GraphQL API (no auth required for public data)."""
    
    platform = "threads"
    url_patterns = [
        "threads.net",
    ]
    supported_actions = ["post", "profile", "replies", "search", "timeline"]
    rate_limit_rpm = 60
    requires_auth = False
    
    GRAPHQL_URL = "https://www.threads.net/api/graphql"
    
    # Default query hashes (used as fallback)
    DEFAULT_QUERY_HASHES = {
        "post": "5672115639492503",
        "profile": "17851374694183129",
        "user_posts": "17849115430193904",
    }
    
    _cached_hashes: Dict[str, str] = {}
    
    def __init__(self, client, settings):
        super().__init__(client, settings)
        # Keep dynamic hashes per instance and always merge the defaults so a
        # partial refresh cannot remove the "profile"/"post" keys.
        self._cached_hashes = {}

    @property
    def QUERY_HASHES(self) -> Dict[str, str]:
        """Return query hashes, fetching dynamic ones if not cached."""
        return {**self.DEFAULT_QUERY_HASHES, **self._cached_hashes}

    async def _ensure_query_hashes(self) -> None:
        """Fetch latest query hashes from Threads page if cache is empty."""
        if self._cached_hashes:
            return
        try:
            html = await self._fetch_html("https://www.threads.net/", engine=self.platform)
            found = self._parse_query_hashes_from_page(html)
            if found:
                self._cached_hashes.update(found)
                log.info("Extracted %d dynamic query hashes from Threads", len(found))
        except Exception as exc:
            log.debug("Could not fetch dynamic query hashes: %s", exc)

    @staticmethod
    def _parse_query_hashes_from_page(html: str) -> Dict[str, str]:
        """Extract query hashes from Threads page source."""
        hashes = {}
        patterns = re.findall(r'queryId["\s:=]+([a-f0-9]{16,})', html, re.IGNORECASE)
        seen = set()
        for h in patterns:
            h = h.lower()
            if h not in seen and 16 <= len(h) <= 32:
                seen.add(h)
                hashes[f"dynamic_{len(hashes)}"] = h
        return hashes
    
    async def scrape_post(self, url: str) -> SocialPost:
        """Scrape a Threads post."""
        post_id = self._extract_post_id(url)
        if not post_id:
            raise ValueError("Could not extract post ID from URL")
        
        return await self._get_post(post_id, url)

    def _extract_post_id(self, url: str) -> Optional[str]:
        """Extract the shortcode from a Threads post URL."""
        match = re.search(r"/post/([^/?#]+)", url)
        if match:
            return match.group(1)
        # Some shared links carry the code as a query parameter.
        match = re.search(r"[?&](?:code|shortcode)=([^&#]+)", url)
        return match.group(1) if match else None
    
    async def scrape_profile(self, username: str) -> SocialProfile:
        """Scrape a Threads profile."""
        # Remove @ if present
        username = username.lstrip("@")
        
        return await self._get_profile(username)
    
    async def get_user_posts(self, username: str, limit: int = 25) -> List[SocialPost]:
        """Get posts from a user."""
        username = username.lstrip("@")
        await self._ensure_query_hashes()
        
        variables = {
            "username": username,
            "first": limit,
        }
        
        try:
            data = await self._graphql_request(self.QUERY_HASHES["user_posts"], variables)
            user = data.get("data", {}).get("user", {})
            posts = user.get("threads", {}).get("edges", [])
            
            results = []
            for edge in posts[:limit]:
                post_data = edge.get("node", {})
                if post_data:
                    post_url = f"https://threads.net/@{username}/post/{post_data.get('code', '')}"
                    results.append(self._normalize_post(post_data, post_url))
            if results:
                return results
        except Exception as exc:
            log.debug("Threads user_posts GraphQL failed: %s", exc)
        
        return await self._timeline_from_web(username, limit)
    
    async def search(self, query: str, limit: int = 25) -> List[SocialPost]:
        """Search Threads posts (public search)."""
        await self._ensure_query_hashes()
        
        variables = {
            "query": query,
            "first": limit,
        }
        
        try:
            data = await self._graphql_request(self.QUERY_HASHES.get("search", self.QUERY_HASHES.get("user_posts")), variables)
            posts = data.get("data", {}).get("search_results", {}).get("edges", [])
            
            results = []
            for edge in posts[:limit]:
                post_data = edge.get("node", {})
                if post_data:
                    post_url = f"https://threads.net/@{post_data.get('owner', {}).get('username', '')}/post/{post_data.get('code', '')}"
                    results.append(self._normalize_post(post_data, post_url))
            if results:
                return results
        except Exception as exc:
            log.debug("Threads search GraphQL failed: %s", exc)
        
        return await self._search_from_web(query, limit)
    
    # Search query hash (derived from profile hash as fallback)
    # Threads search uses same query hash as user posts in many versions
    
    async def _get_post(self, post_id: str, url: str) -> SocialPost:
        """Get a single post by ID (GraphQL, then server-rendered page)."""
        try:
            await self._ensure_query_hashes()
            variables = {"shortcode": post_id}
            data = await self._graphql_request(self.QUERY_HASHES["post"], variables)
            
            post = data.get("data", {}).get("xdt_shortcode_media", {})
            if post:
                return self._normalize_post(post, url)
        except Exception as exc:
            log.debug("Threads post GraphQL failed: %s", exc)
        
        html = await self._fetch_html(url, engine=f"{self.platform}:web")
        post = self._post_from_web(html, post_id, url)
        if post:
            return post
        raise ValueError("Post not found")
    
    async def _get_profile(self, username: str) -> SocialProfile:
        """Get profile by username (GraphQL, then server-rendered page)."""
        try:
            await self._ensure_query_hashes()
            variables = {"username": username}
            data = await self._graphql_request(self.QUERY_HASHES["profile"], variables)
            
            user = data.get("data", {}).get("user", {})
            if user:
                return self._normalize_profile(user, username)
        except Exception as exc:
            log.debug("Threads profile GraphQL failed: %s", exc)
        
        url = f"https://www.threads.net/@{username}"
        html = await self._fetch_html(url, engine=f"{self.platform}:web")
        profile = self._profile_from_web(html, username, url)
        if profile:
            return profile
        raise ValueError("Profile not found")

    # -- Server-rendered page fallbacks -------------------------------------

    @staticmethod
    def _meta_tags(html: str) -> Dict[str, str]:
        data: Dict[str, str] = {}
        for tag in re.findall(r"<meta\b[^>]*>", html, re.IGNORECASE):
            attrs: Dict[str, str] = {}
            for m in re.finditer(r'([\w:-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', tag):
                attrs[m.group(1).lower()] = _html.unescape(m.group(2) or m.group(3) or "")
            key = attrs.get("property") or attrs.get("name")
            content = attrs.get("content")
            if key and content:
                data[key.lower()] = content
        return data

    @staticmethod
    def _json_blobs(html: str) -> List[Any]:
        blobs: List[Any] = []
        patterns = [
            r'<script[^>]*type=["\']application/json["\'][^>]*>(.*?)</script>',
            r'<script[^>]*data-sjs[^>]*>(.*?)</script>',
        ]
        for pattern in patterns:
            for match in re.findall(pattern, html, re.DOTALL | re.IGNORECASE):
                raw = match.strip()
                if not raw or raw[0] not in "[{":
                    continue
                try:
                    blobs.append(json.loads(raw))
                except json.JSONDecodeError:
                    continue
        return blobs

    @classmethod
    def _walk_dicts(cls, value: Any) -> Iterator[Dict[str, Any]]:
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from cls._walk_dicts(child)
        elif isinstance(value, list):
            for child in value:
                yield from cls._walk_dicts(child)

    def _post_from_web(self, html: str, post_id: str, url: str) -> Optional[SocialPost]:
        for data in self._walk_dicts(self._json_blobs(html)):
            code = str(data.get("code") or data.get("pk") or "")
            if code and code != str(post_id):
                continue
            if "caption" not in data and "like_count" not in data and "user" not in data:
                continue
            if "caption" in data or "like_count" in data:
                return self._normalize_post(data, url)
        
        meta = self._meta_tags(html)
        text = meta.get("og:description") or meta.get("description") or ""
        title = meta.get("og:title") or ""
        username = ""
        m = re.search(r"threads\.(?:net|com)/@([^/?#]+)", url)
        if m:
            username = m.group(1)
        image = meta.get("og:image", "")
        if text or title or image:
            return build_post(
                platform="threads",
                post_type="post",
                url=url,
                id=post_id,
                text=text or title,
                timestamp=None,
                author={"username": username, "display_name": title.replace(" (@%s) on Threads" % username, "") if username else title},
                engagement={},
                media=[{"type": "image", "url": image}] if image else [],
            )
        return None

    def _profile_from_web(self, html: str, username: str, url: str) -> Optional[SocialProfile]:
        for data in self._walk_dicts(self._json_blobs(html)):
            if str(data.get("username", "")).lower() != username.lower():
                continue
            if not any(k in data for k in ("follower_count", "biography", "profile_pic_url", "full_name")):
                continue
            return self._normalize_profile(data, username)
        
        meta = self._meta_tags(html)
        title = meta.get("og:title") or ""
        description = meta.get("og:description") or meta.get("description") or ""
        image = meta.get("og:image", "")
        if title or description or image:
            return build_profile(
                platform="threads",
                username=username,
                url=url,
                profile_data={"author": {
                    "username": username,
                    "display_name": title.replace(" (@%s) on Threads" % username, ""),
                    "avatar": image,
                    "bio": description,
                }, "engagement": {}, "id": username},
            )
        return None

    def _posts_from_web(self, html: str, limit: int) -> List[SocialPost]:
        results: List[SocialPost] = []
        seen = set()
        for data in self._walk_dicts(self._json_blobs(html)):
            code = str(data.get("code") or "")
            if not code or code in seen:
                continue
            if "caption" not in data and "like_count" not in data:
                continue
            owner = data.get("user") or data.get("owner") or {}
            username = owner.get("username", "") if isinstance(owner, dict) else ""
            post_url = f"https://www.threads.net/@{username}/post/{code}"
            results.append(self._normalize_post(data, post_url))
            seen.add(code)
            if len(results) >= limit:
                return results
        
        for username, code in re.findall(
            r"threads\.(?:net|com)/@([^/\"'?#]+)/post/([^/\"'?#]+)", html
        ):
            if code in seen:
                continue
            results.append(build_post(
                platform="threads",
                post_type="post",
                url=f"https://www.threads.net/@{username}/post/{code}",
                id=code,
                text="",
                timestamp=None,
                author={"username": username},
                engagement={},
                media=[],
            ))
            seen.add(code)
            if len(results) >= limit:
                break
        return results

    async def _timeline_from_web(self, username: str, limit: int) -> List[SocialPost]:
        url = f"https://www.threads.net/@{username}"
        html = await self._fetch_html(url, engine=f"{self.platform}:web")
        results = self._posts_from_web(html, limit)
        return [p for p in results if p["data"].get("author", {}).get("username", "").lower() in ("", username.lower())][:limit]

    async def _search_from_web(self, query: str, limit: int) -> List[SocialPost]:
        url = f"https://www.threads.net/search?q={quote(query)}"
        html = await self._fetch_html(url, engine=f"{self.platform}:web")
        return self._posts_from_web(html, limit)
    
    async def _graphql_request(self, query_hash: str, variables: Dict[str, Any]) -> Dict[str, Any]:
        """Make GraphQL request to Threads API."""
        params = {
            "query_hash": query_hash,
            "variables": json.dumps(variables),
        }
        
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "X-IG-App-ID": "936619743392459",  # Threads app ID
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        }
        
        text, resp = await self.client.post(self.GRAPHQL_URL, engine=self.platform, data=params, extra_headers=headers)
        if resp.status_code == 429:
            raise RateLimitError("threads")
        resp.raise_for_status()
        
        return resp.json()
    
    def _normalize_post(self, data: Dict[str, Any], url: str) -> SocialPost:
        """Normalize Threads post."""
        author_data = data.get("user", {}) or data.get("owner", {})
        if not isinstance(author_data, dict):
            author_data = {}
        
        author = {
            "username": author_data.get("username", ""),
            "display_name": author_data.get("full_name", ""),
            "avatar": author_data.get("profile_pic_url", ""),
            "verified": author_data.get("is_verified", False),
            "followers": author_data.get("follower_count"),
        }
        
        engagement = {
            "likes": data.get("like_count"),
            "replies": data.get("comment_count"),
            "reposts": data.get("repost_count", 0),
            "quotes": data.get("quote_count", 0),
        }
        
        caption = data.get("caption")
        if isinstance(caption, dict):
            text = caption.get("text", "") or ""
        elif isinstance(caption, str):
            text = caption
        else:
            text = data.get("text", "") or ""
        
        media = []
        if data.get("__typename") == "XDTGraphVideo":
            media.append({
                "type": "video",
                "url": data.get("video_url", ""),
                "thumbnail": data.get("display_url", ""),
                "duration": data.get("video_duration"),
            })
        elif data.get("display_url"):
            media.append({
                "type": "image",
                "url": data.get("display_url", ""),
                "thumbnail": data.get("thumbnail_url", ""),
            })
        
        # Handle carousel
        for child in data.get("edge_sidecar_to_children", {}).get("edges", []):
            child_node = child.get("node", {})
            if child_node.get("display_url"):
                media.append({
                    "type": "image",
                    "url": child_node.get("display_url", ""),
                    "thumbnail": child_node.get("thumbnail_url", ""),
                })
        
        return build_post(
            platform="threads",
            post_type="post",
            url=url,
            id=data.get("code", "") or data.get("id", ""),
            text=text,
            timestamp=data.get("taken_at"),
            author=author,
            engagement=engagement,
            media=media,
        )
    
    def _normalize_profile(self, data: Dict[str, Any], username: str) -> SocialProfile:
        """Normalize Threads profile."""
        author = {
            "username": data.get("username", username),
            "display_name": data.get("full_name", ""),
            "avatar": data.get("profile_pic_url", ""),
            "verified": data.get("is_verified", False),
            "followers": data.get("follower_count"),
            "following": data.get("following_count"),
            "posts_count": data.get("media_count"),
            "bio": data.get("biography", ""),
            "location": "",
        }
        
        return build_profile(
            platform="threads",
            username=username,
            url=f"https://threads.net/@{username}",
            profile_data={"author": author, "engagement": {}, "id": data.get("id")},
        )
    
    def extract_identifier(self, url: str) -> Optional[str]:
        """Extract post ID or username from Threads URL."""
        # Post: threads.net/@username/post/POST_ID
        match = re.search(r"@([^/]+)/post/([^/]+)", url)
        if match:
            return match.group(2)
        
        # Profile: threads.net/@username
        match = re.search(r"threads\.net/@([^/?]+)", url)
        if match:
            return match.group(1)
        
        return None
    
    async def scrape_timeline(self, username: str, limit: int = 20) -> List[SocialPost]:
        """Get posts from a user's timeline (alias for get_user_posts)."""
        return await self.get_user_posts(username, limit)
    
    @classmethod
    def extract_identifier_class(cls, url: str) -> Optional[str]:
        """Class method to extract identifier without instantiation."""
        # Post: threads.net/@username/post/POST_ID
        match = re.search(r"@([^/]+)/post/([^/]+)", url)
        if match:
            return match.group(2)
        
        # Profile: threads.net/@username
        match = re.search(r"threads\.net/@([^/?]+)", url)
        if match:
            return match.group(1)
        
        return None


# Register the scraper
registry.register(ThreadsScraper)