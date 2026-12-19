"""Facebook scraper using public GraphQL endpoints (requires cookies for full access)."""

from __future__ import annotations

import html as _html
import json
import re
from typing import Any, Dict, Iterable, List, Optional

from jiro.scraping.social.base import BaseSocialScraper, SocialPost, SocialProfile, registry
from jiro.scraping.social.normalizer import build_post, build_profile, normalize_number
from jiro.log import get_logger

log = get_logger("jiro.scraping.social.facebook")


class FacebookScraper(BaseSocialScraper):
    """Facebook scraper using public GraphQL endpoints (cookies required for most data)."""
    
    platform = "facebook"
    url_patterns = [
        "facebook.com",
        "fb.com",
        "fb.watch",
    ]
    supported_actions = ["post", "profile", "page", "group", "video", "photo", "search", "timeline"]
    rate_limit_rpm = 20
    requires_auth = True
    
    GRAPHQL_URL = "https://www.facebook.com/api/graphql/"
    
    def __init__(self, client, settings):
        super().__init__(client, settings)
        self.sessionid = settings.social.get("facebook", {}).get("sessionid", "") if settings else ""
        self.c_user = settings.social.get("facebook", {}).get("c_user", "") if settings else ""
        self._lsd_token: Optional[str] = None
    
    def _get_headers(self, lsd_token: Optional[str] = None) -> Dict[str, str]:
        """Get headers for Facebook requests."""
        token = lsd_token or self._lsd_token or ""
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
        }
        if token:
            headers["X-FB-LSD"] = token
        if self.c_user and self.sessionid:
            headers["Cookie"] = f"c_user={self.c_user}; xs={self.sessionid}"
        return headers

    async def _ensure_lsd_token(self, url: str) -> None:
        """Fetch X-FB-LSD token from Facebook page HTML."""
        if self._lsd_token:
            return
        try:
            html = await self._fetch_html(url, engine=self.platform)
            self._lsd_token = self._extract_lsd_token(html)
            if self._lsd_token:
                log.debug("Extracted X-FB-LSD token from Facebook page")
        except Exception as exc:
            log.debug("Could not extract X-FB-LSD token: %s", exc)

    @staticmethod
    def _extract_lsd_token(html: str) -> Optional[str]:
        """Extract X-FB-LSD token from Facebook HTML."""
        # Pattern 1: hidden input field
        m = re.search(r'name="lsd"\s+value="([^"]+)"', html)
        if m:
            return m.group(1)
        # Pattern 2: in JS/config data
        m = re.search(r'"lsd"\s*:\s*"([^"]+)"', html)
        if m:
            return m.group(1)
        # Pattern 3: __RELAY_INIT__ or similar
        m = re.search(r'LSD:\s*\[\s*["\']([^"\']+)["\']', html)
        if m:
            return m.group(1)
        return None
    
    async def scrape_post(self, url: str) -> SocialPost:
        """Scrape a Facebook post."""
        post_id = self._extract_post_id(url)
        if not post_id:
            raise ValueError("Could not extract post ID from URL")
        try:
            await self._ensure_lsd_token(url)
            html = await self._fetch_html(url)
            post = self._extract_from_html(html, url)
            if self._post_has_content(post):
                return post
        except Exception as exc:
            log.debug("Facebook HTML post extraction failed: %s", exc)

        try:
            results = await self._web_search_posts(
                post_id, 5, site="facebook.com", url_must_contain=post_id
            )
            if results:
                return results[0]
            results = await self._web_search_posts(url, 5, site="facebook.com")
            if results:
                return results[0]
        except Exception:
            log.debug("Facebook web search post fallback failed", exc_info=True)
        raise ValueError("Could not extract post data from Facebook page")
    
    async def scrape_profile(self, username: str) -> SocialProfile:
        """Scrape a Facebook profile/page."""
        username = (username or "").strip().lstrip("@").rstrip("/")
        if "facebook.com" in username:
            url = username if username.startswith("http") else f"https://{username}"
            ident = self.extract_identifier(url)
            username = (ident or username).strip()
        else:
            url = f"https://www.facebook.com/{username}"
        try:
            await self._ensure_lsd_token(url)
            html = await self._fetch_html(url)
            profile = self._extract_profile_from_html(html, url)
            pdata = self._profile_data(profile)
            if pdata.get("display_name") or pdata.get("bio"):
                return profile
        except Exception as exc:
            log.debug("Facebook HTML profile extraction failed: %s", exc)

        try:
            results = await self._web_search_posts(username, 3, site="facebook.com")
            if results:
                first = results[0]
                fdata = first.get("data", {}) if isinstance(first, dict) else {}
                fauthor = fdata.get("author", {}) if isinstance(fdata, dict) else {}
                raw_title = fauthor.get("display_name", "") or first.get("title", "")
                title = raw_title.split(" | ")[0].strip() if raw_title else username
                return build_profile(
                    platform="facebook",
                    username=username,
                    url=url,
                    profile_data={
                        "author": {
                            "username": username,
                            "display_name": title or username,
                            "bio": fdata.get("text", ""),
                            "profile_url": url,
                        },
                        "engagement": {},
                    },
                )
        except Exception:
            log.debug("Facebook web search profile fallback failed", exc_info=True)
        raise ValueError("Could not extract profile data from Facebook page")
    
    async def search(self, query: str, limit: int = 25) -> List[SocialPost]:
        """Search Facebook (public HTML with search-index fallback)."""
        search_url = f"https://www.facebook.com/search/posts/?q={query}"
        try:
            await self._ensure_lsd_token(search_url)
            if self._lsd_token:
                html = await self._fetch_html(search_url)
                results = self._parse_search_results(html, limit)
                if results:
                    return results
        except Exception:
            log.debug("Facebook HTML search failed", exc_info=True)

        try:
            results = await self._web_search_posts(query, limit, site="facebook.com")
            if results:
                return results[:limit]
        except Exception:
            log.debug("Facebook web search fallback failed", exc_info=True)
        return []

    def _parse_search_results(self, html: str, limit: int) -> List[SocialPost]:
        """Parse Facebook search results from HTML."""
        results = []
        
        # Try JSON-LD extraction
        json_ld_data = self._extract_json_ld(html)
        for data in json_ld_data:
            if isinstance(data, dict):
                types = data.get("@type", [])
                if isinstance(types, str):
                    types = [types]
                if any(t in ["SocialMediaPosting", "Article", "BlogPosting"] for t in types):
                    results.append(self._normalize_post(data, data.get("url", "")))
        
        # Try __comet_data extraction from Facebook's internal data
        comet_match = re.search(r'__comet_data\s*=\s*({.+?});\s*\n', html, re.DOTALL)
        if comet_match:
            try:
                comet_data = json.loads(comet_match.group(1))
                # Parse comet data for search results
                for key, val in comet_data.items():
                    if isinstance(val, dict) and "data" in val:
                        results.extend(self._parse_comet_search(val["data"], limit))
            except Exception:
                log.debug("silenced fallback", exc_info=True)
        
        return results[:limit]

    def _parse_comet_search(self, data: Any, limit: int) -> List[SocialPost]:
        """Parse Facebook Comet internal search data."""
        results = []
        try:
            if isinstance(data, dict):
                for edge in data.get("edges", [])[:limit]:
                    node = edge.get("node", {})
                    if node.get("story"):
                        post = node["story"]
                        results.append(build_post(
                            platform="facebook",
                            post_type="post",
                            url=post.get("url", ""),
                            id=post.get("id", ""),
                            text=post.get("message", {}).get("text", "") if isinstance(post.get("message"), dict) else str(post.get("message", "")),
                            timestamp=post.get("timestamp", {}).get("time", 0),
                            author={
                                "username": post.get("actors", [{}])[0].get("name", "") if post.get("actors") else "",
                            },
                            engagement={
                                "likes": post.get("like_count", 0),
                                "comments": post.get("comment_count", 0),
                                "shares": post.get("share_count", 0),
                            },
                            media=[],
                        ))
        except Exception:
            log.debug("silenced fallback", exc_info=True)
        return results
    
    def _iter_ld(self, html: str) -> Iterable[Dict[str, Any]]:
        """Yield JSON-LD objects, descending into @graph and mainEntity."""
        for data in self._extract_json_ld(html):
            if not isinstance(data, dict):
                continue
            yield data
            graph = data.get("@graph")
            if isinstance(graph, list):
                for child in graph:
                    if isinstance(child, dict):
                        yield child
            main = data.get("mainEntity")
            if isinstance(main, dict):
                yield main

    def _extract_from_html(self, html: str, url: str) -> SocialPost:
        """Extract post data from HTML using JSON-LD and meta tags."""
        post_data = None
        for data in self._iter_ld(html):
            types = data.get("@type", [])
            if isinstance(types, str):
                types = [types]
            if any(t in ["SocialMediaPosting", "Article", "VideoObject", "BlogPosting"] for t in types):
                post_data = data
                break
        
        if not post_data:
            post_data = self._extract_meta_tags(html)
        
        if not post_data:
            raise ValueError("Could not extract post data from Facebook page")
        
        return self._normalize_post(post_data, url)
    
    def _extract_profile_from_html(self, html: str, url: str) -> SocialProfile:
        """Extract profile/page data from HTML."""
        profile_data = None
        for data in self._iter_ld(html):
            types = data.get("@type", [])
            if isinstance(types, str):
                types = [types]
            if any(t in ["Person", "ProfilePage", "Organization", "Page"] for t in types):
                if isinstance(data.get("mainEntity"), dict):
                    profile_data = data["mainEntity"]
                else:
                    profile_data = data
                break
        
        if not profile_data:
            profile_data = self._extract_meta_tags(html)
        
        if not profile_data:
            raise ValueError("Could not extract profile data from Facebook page")
        
        return self._normalize_profile(profile_data, url)
    
    def _extract_json_ld(self, html: str) -> List[Dict[str, Any]]:
        """Extract JSON-LD structured data from HTML."""
        results = []
        
        # Find all script tags with type="application/ld+json"
        pattern = r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>'
        matches = re.findall(pattern, html, re.DOTALL | re.IGNORECASE)
        
        for match in matches:
            try:
                data = json.loads(match.strip())
                if isinstance(data, list):
                    results.extend(data)
                else:
                    results.append(data)
            except json.JSONDecodeError:
                continue
        
        return results
    
    def _extract_meta_tags(self, html: str) -> Dict[str, Any]:
        """Extract Open Graph and Facebook meta tags (any attribute order)."""
        data: Dict[str, Any] = {}
        for tag in re.findall(r"<meta\b[^>]*>", html, re.IGNORECASE):
            attrs: Dict[str, str] = {}
            for m in re.finditer(r'([\w:-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', tag):
                attrs[m.group(1).lower()] = _html.unescape(m.group(2) or m.group(3) or "")
            key = attrs.get("property") or attrs.get("name")
            content = attrs.get("content", "")
            if key and content:
                data.setdefault(key.lower(), content)
        
        # Look for fb:profile_id or fb:page_id
        profile_id_pattern = r'"profile_id"\s*:\s*(\d+)'
        match = re.search(profile_id_pattern, html)
        if match:
            data["fb:profile_id"] = match.group(1)
        
        page_id_pattern = r'"page_id"\s*:\s*(\d+)'
        match = re.search(page_id_pattern, html)
        if match:
            data["fb:page_id"] = match.group(1)
        
        return data
    
    def _normalize_post(self, data: Dict[str, Any], url: str) -> SocialPost:
        """Normalize Facebook post."""
        author = {
            "username": data.get("author", {}).get("name", "") if isinstance(data.get("author"), dict) else data.get("author", ""),
            "display_name": data.get("author", {}).get("name", "") if isinstance(data.get("author"), dict) else data.get("author", ""),
            "avatar": data.get("author", {}).get("image", "") if isinstance(data.get("author"), dict) else data.get("og:image", ""),
        }
        
        engagement = {
            "likes": normalize_number(data.get("interactionStatistic", {}).get("userInteractionCount")) if isinstance(data.get("interactionStatistic"), dict) else None,
            "comments": None,
            "shares": None,
        }
        
        media = []
        # Images from og:image
        og_images = data.get("og:image")
        if og_images:
            images = og_images if isinstance(og_images, list) else [og_images]
            for img in images:
                media.append({"type": "image", "url": img})
        
        # Video from og:video
        if data.get("og:video"):
            videos = data["og:video"] if isinstance(data["og:video"], list) else [data["og:video"]]
            for vid in videos:
                media.append({"type": "video", "url": vid})
        
        return build_post(
            platform="facebook",
            post_type="post",
            url=url,
            id=data.get("@id", "") or data.get("fb:post_id", "") or url.split("/")[-1],
            text=data.get("text", "") or data.get("description", "") or data.get("og:description", ""),
            timestamp=data.get("datePublished") or data.get("dateCreated"),
            author=author,
            engagement=engagement,
            media=media,
        )
    
    def _normalize_profile(self, data: Dict[str, Any], url: str) -> SocialProfile:
        """Normalize Facebook profile/page."""
        username = self.extract_identifier(url) or url.split("/")[-1].rstrip("/")
        
        description = data.get("description", "") or data.get("og:description", "")
        followers = normalize_number(data.get("followers_count") or data.get("fb:followers_count"))
        if followers is None and description:
            m = re.search(r"([\d.,]+\s*[KMB]?)\s+followers", description, re.IGNORECASE)
            if m:
                followers = normalize_number(m.group(1).replace(" ", ""))

        author = {
            "username": username,
            "display_name": data.get("name", "") or data.get("og:title", ""),
            "avatar": data.get("image", "") or data.get("og:image", ""),
            "verified": data.get("isVerified", False) or data.get("verified", False),
            "followers": followers,
            "bio": description,
            "location": data.get("location", {}).get("name", "") if isinstance(data.get("location"), dict) else "",
        }
        
        return build_profile(
            platform="facebook",
            username=username,
            url=url,
            profile_data={"author": author, "engagement": {}, "id": data.get("@id", "") or data.get("fb:profile_id") or data.get("fb:page_id")},
        )
    
    async def scrape_timeline(self, username: str, limit: int = 20) -> List[SocialPost]:
        """Get recent posts from a Facebook page."""
        username = (username or "").strip().lstrip("@").rstrip("/")
        if "facebook.com" in username:
            page_url = username if username.startswith("http") else f"https://{username}"
            username = (self.extract_identifier(page_url) or username).strip()
        else:
            page_url = f"https://www.facebook.com/{username}"
        try:
            await self._ensure_lsd_token(page_url)
            html = await self._fetch_html(page_url, engine=self.platform)
            results = self._parse_page_posts(html, page_url, limit)
            if results:
                return results
        except Exception as exc:
            log.debug("Facebook timeline HTML failed: %s", exc)
        try:
            results = await self._web_search_posts(username, limit, site="facebook.com")
            if results:
                return results[:limit]
        except Exception:
            log.debug("Facebook web search timeline fallback failed", exc_info=True)
        return []

    def _parse_page_posts(self, html: str, base_url: str, limit: int) -> List[SocialPost]:
        """Parse page posts from Facebook HTML."""
        results = []
        
        # Try JSON-LD
        for data in self._iter_ld(html):
            types = data.get("@type", [])
            if isinstance(types, str):
                types = [types]
            if any(t in ["SocialMediaPosting", "Article", "BlogPosting"] for t in types):
                results.append(self._normalize_post(data, data.get("url", base_url)))
        
        # Try __comet_data
        comet_match = re.search(r'__comet_data\s*=\s*({.+?});\s*\n', html, re.DOTALL)
        if comet_match:
            try:
                comet_data = json.loads(comet_match.group(1))
                for key, val in comet_data.items():
                    if isinstance(val, dict) and "data" in val:
                        posts = self._parse_comet_search(val["data"], limit)
                        results.extend(posts)
            except Exception:
                log.debug("silenced fallback", exc_info=True)
        
        return results[:limit]
    
    def _extract_post_id(self, url: str) -> Optional[str]:
        """Extract post ID from Facebook URL."""
        patterns = [
            r"facebook\.com/.*/posts/(\d+)",
            r"facebook\.com/.*/videos/(\d+)",
            r"facebook\.com/.*/photos/(\d+)",
            r"fb\.watch/(\w+)",
            r"story_fbid=(\d+)",
            r"fbid=(\d+)",
        ]
        for pattern in patterns:
            match = re.search(pattern, url)
            if match:
                return match.group(1)
        return None
    
    def extract_identifier(self, url: str) -> Optional[str]:
        """Extract post ID or username from Facebook URL."""
        post_id = self._extract_post_id(url)
        if post_id:
            return post_id
        
        # Profile/page
        match = re.search(r"facebook\.com/profile\.php\?id=(\d+)", url)
        if match:
            return match.group(1)
        match = re.search(r"facebook\.com/([^/?#]+)", url)
        if match and match.group(1) not in ("share", "sharer", "share.php", "profile.php"):
            return match.group(1)
        
        match = re.search(r"fb\.com/([^/?#]+)", url)
        if match:
            return match.group(1)
        
        return None


# Register the scraper
registry.register(FacebookScraper)