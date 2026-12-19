"""Instagram scraper with 3-backend fallback: Mobile API → GraphQL → Playwright.

Mobile API (i.instagram.com) provides richer data without browser. GraphQL works
with public query hashes. Playwright is the last-resort fallback.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Dict, List, Optional

from jiro.scraping.social.base import BaseSocialScraper, RateLimitError, SocialPost, SocialProfile, registry
from jiro.scraping.social.normalizer import build_post, build_profile, normalize_number
from jiro.log import get_logger

log = get_logger("jiro.scraping.social.instagram")


class InstagramScraper(BaseSocialScraper):
    """Instagram scraper with mobile API, GraphQL, and Playwright backends."""
    
    platform = "instagram"
    url_patterns = ["instagram.com", "instagr.am"]
    supported_actions = ["post", "profile", "reel", "story", "tag", "highlights", "comments", "search"]
    rate_limit_rpm = 30
    requires_auth = True
    
    BACKENDS = ["mobile_api", "graphql", "playwright"]
    
    GRAPHQL_URL = "https://www.instagram.com/graphql/query/"
    MOBILE_API_BASE = "https://i.instagram.com/api/v1"
    
    # GraphQL query hashes (auto-refreshed)
    DEFAULT_QUERY_HASHES = {
        "post": "b3055c01b4b222b8a47db1c2817f37ba",
        "profile": "c9100bf9110dd6361671f113dd02e7d6",
        "user_posts": "69cba40317214236af40e7efa697781d",
        "reels": "5a3f3b5c3e4c3b5a3f3b5c3e4c3b5a3f",
        "comments": "bc3296d44b082fc75d3d3d5e3f9a1a78",
    }
    
    _cached_hashes: Dict[str, str] = {}
    
    def __init__(self, client, settings):
        super().__init__(client, settings)
        cfg = settings.social.get("instagram", {}) if settings else {}
        self.sessionid = cfg.get("sessionid", "")
        self.ds_user_id = cfg.get("ds_user_id", "")
        self.csrf_token = cfg.get("csrf_token", "")
        self.backend = cfg.get("backend", "auto")
    
    def _get_headers(self, mobile: bool = False) -> Dict[str, str]:
        """Get headers for Instagram requests."""
        if mobile:
            headers = {
                "User-Agent": "Instagram 301.0.0.31.109 Android (33/13; 420dpi; 1080x2400; samsung; SM-G991B; o1s; exynos2100; en_US; 527869258)",
                "X-IG-App-ID": "567067343352127",
                "X-IG-Connection-Type": "WIFI",
                "X-IG-Capabilities": "AQ==",
                "Accept-Language": "en-US",
                "Accept-Encoding": "gzip, deflate",
            }
        else:
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
                "X-IG-App-ID": "936619743392459",
                "X-Requested-With": "XMLHttpRequest",
            }
        
        if self.sessionid:
            headers["Cookie"] = f"sessionid={self.sessionid}"
            if self.csrf_token:
                headers["X-CSRFToken"] = self.csrf_token
        
        return headers
    
    async def _ensure_query_hashes(self) -> None:
        """Fetch latest query hashes from Instagram if cache is empty."""
        if self._cached_hashes:
            return
        try:
            html = await self._fetch_html("https://www.instagram.com/", engine=self.platform)
            found = self._parse_query_hashes_from_page(html)
            if found:
                self._cached_hashes.update(found)
                log.info("Extracted %d dynamic query hashes", len(found))
        except Exception as exc:
            log.debug("Could not fetch dynamic query hashes: %s", exc)
    
    @staticmethod
    def _parse_query_hashes_from_page(html: str) -> Dict[str, str]:
        hashes = {}
        patterns = re.findall(r'queryId["\s:=]+([a-f0-9]{32})', html, re.IGNORECASE)
        seen = set()
        for h in patterns:
            h = h.lower()
            if h not in seen and len(h) == 32:
                seen.add(h)
                hashes[f"dynamic_{len(hashes)}"] = h
        return hashes
    
    @property
    def QUERY_HASHES(self) -> Dict[str, str]:
        if not self._cached_hashes:
            self._cached_hashes = dict(self.DEFAULT_QUERY_HASHES)
        return self._cached_hashes
    
    # =========================================================================
    # Public API
    # =========================================================================
    
    async def scrape_post(self, url: str) -> SocialPost:
        shortcode = self._extract_shortcode(url)
        if not shortcode:
            raise ValueError("Could not extract shortcode from URL")
        
        backends = self._get_backend_order()
        errors = []
        
        for backend in backends:
            try:
                if backend == "mobile_api":
                    return await self._scrape_mobile(shortcode, url)
                elif backend == "graphql":
                    return await self._scrape_graphql(shortcode, url)
                elif backend == "playwright":
                    return await self._scrape_playwright(url)
            except Exception as e:
                log.debug("Instagram backend %s failed: %s", backend, e)
                errors.append((backend, str(e)))
                continue

        # Fallback 1: public post page OG meta served to crawl user agents.
        try:
            post = await self._scrape_post_bot_html(shortcode, url)
            if self._post_has_content(post):
                return post
        except Exception as e:
            log.debug("Instagram bot-UA post fallback failed: %s", e)

        # Fallback 2: public embed page metadata (works in some regions).
        try:
            post = await self._scrape_post_embed(shortcode, url)
            if self._post_has_content(post):
                return post
        except Exception as e:
            log.debug("Instagram embed fallback failed: %s", e)

        # Fallback 2: search index (Bing) for the shortcode.
        try:
            results = await self._web_search_posts(
                shortcode, 5, site="instagram.com", url_must_contain=shortcode
            )
            if results:
                return results[0]
        except Exception as e:
            log.debug("Instagram web search post fallback failed: %s", e)

        raise ValueError(f"All Instagram backends failed for {shortcode}: {errors}")
    
    async def scrape_profile(self, username: str) -> SocialProfile:
        username = username.lstrip("@")
        backends = self._get_backend_order()
        errors = []
        
        for backend in backends:
            try:
                if backend == "mobile_api":
                    return await self._scrape_profile_mobile(username)
                elif backend == "graphql":
                    return await self._scrape_profile_graphql(username)
                elif backend == "playwright":
                    return await self._scrape_profile_playwright(username)
            except Exception as e:
                log.debug("Instagram profile backend %s failed: %s", backend, e)
                errors.append((backend, str(e)))
                continue

        # Fallback: Googlebot / mobile UA receives public OG meta tags.
        try:
            return await self._scrape_profile_bot_html(username)
        except Exception as e:
            log.debug("Instagram bot-UA profile fallback failed: %s", e)

        raise ValueError(f"All Instagram backends failed for profile {username}: {errors}")
    
    async def get_user_posts(self, username: str, limit: int = 25) -> List[SocialPost]:
        """Get posts from a user with pagination."""
        username = username.lstrip("@")
        
        # Try mobile API first (best pagination)
        try:
            results = await self._get_feed_mobile(username, limit)
            if results:
                return results
        except Exception:
            log.debug("Mobile feed failed", exc_info=True)
        
        # GraphQL pagination
        try:
            results = await self._get_feed_graphql(username, limit)
            if results:
                return results
        except Exception:
            log.debug("GraphQL feed failed", exc_info=True)
        
        # Playwright
        try:
            results = await self._get_feed_playwright(username, limit)
            if results:
                return results
        except Exception:
            log.debug("Playwright feed failed", exc_info=True)
        
        # Fallback: search index (Yahoo) restricted to post/reel URLs. A plain
        # site:instagram.com query mostly returns profile and landing pages.
        reserved = {"", "p", "reel", "reels", "signin", "login", "explore", "accounts", "about"}
        for site in ("instagram.com/p", "instagram.com/reel"):
            try:
                results = await self._web_search_posts(username, max(limit * 2, 6), site=site)
                posts = []
                seen_urls = set()
                for p in results:
                    data = p.get("data", p) if isinstance(p, dict) else {}
                    url = (p.get("url") if isinstance(p, dict) else "") or data.get("url") or ""
                    if "/p/" not in url and "/reel/" not in url:
                        continue
                    tail = url.rstrip("/").rsplit("/", 1)[-1].split("?")[0].lower()
                    if tail in reserved or url in seen_urls:
                        continue
                    seen_urls.add(url)
                    posts.append(p)
                    if len(posts) >= limit:
                        break
                if posts:
                    return posts[:limit]
            except Exception:
                log.debug("Instagram web search timeline fallback failed", exc_info=True)
        return []
    
    async def scrape_timeline(self, username: str, limit: int = 20) -> List[SocialPost]:
        """Alias for user posts timeline."""
        return await self.get_user_posts(username.lstrip("@"), limit)

    async def scrape_tag(self, tag: str, limit: int = 25) -> List[SocialPost]:
        """Scrape posts for a hashtag (web search fallback)."""
        tag = (tag or "").strip().lstrip("#").lstrip("@")
        if "instagram.com" in tag:
            match = re.search(r"/explore/tags/([^/?#]+)", tag)
            if match:
                tag = match.group(1)
        if not tag:
            return []
        try:
            results = await self._web_search_posts(f"#{tag}", limit, site="instagram.com")
            if results:
                return results[:limit]
        except Exception:
            log.debug("Instagram tag web search failed", exc_info=True)
        # HTML fallback: collect shortcodes from the tag page.
        try:
            html = await self._fetch_html(
                f"https://www.instagram.com/explore/tags/{tag}/",
                engine=f"{self.platform}:web",
                headers=self._bot_headers(),
            )
            posts: List[SocialPost] = []
            seen = set()
            for kind, code in re.findall(r"/(p|reel)/([A-Za-z0-9_-]{6,})", html):
                if code in seen:
                    continue
                seen.add(code)
                posts.append(build_post(
                    platform="instagram",
                    post_type="reel" if kind == "reel" else "post",
                    url=f"https://www.instagram.com/{kind}/{code}/",
                    id=code,
                    text="",
                    timestamp=None,
                    author={},
                    engagement={},
                    media=[],
                    tags=[tag],
                ))
                if len(posts) >= limit:
                    break
            return posts
        except Exception:
            log.debug("Instagram tag HTML fallback failed", exc_info=True)
        return []

    async def search(self, query: str, limit: int = 25) -> List[SocialPost]:
        """Search Instagram posts."""
        # Mobile API search
        try:
            results = await self._search_mobile(query, limit)
            if results:
                return results
        except Exception:
            log.debug("Mobile search failed", exc_info=True)
        
        # Web search
        try:
            results = await self._search_web(query, limit)
            if results:
                return results
        except Exception:
            log.debug("Web search failed", exc_info=True)

        # Last resort: search index (Bing)
        try:
            results = await self._web_search_posts(query, limit, site="instagram.com")
            if results:
                return results[:limit]
        except Exception:
            log.debug("Instagram web search fallback failed", exc_info=True)
        return []
    
    async def scrape_comments(self, url: str, limit: int = 50) -> List[Dict[str, Any]]:
        """Scrape comments for a post."""
        shortcode = self._extract_shortcode(url)
        if not shortcode:
            raise ValueError("Could not extract shortcode from URL")
        
        # Mobile API comments
        try:
            return await self._get_comments_mobile(shortcode, limit)
        except Exception:
            log.debug("Mobile comments failed", exc_info=True)
        
        # GraphQL comments
        try:
            return await self._get_comments_graphql(shortcode, limit)
        except Exception:
            log.debug("GraphQL comments failed", exc_info=True)
        
        return []
    
    def _get_backend_order(self) -> List[str]:
        if self.backend == "auto":
            return self.BACKENDS
        elif self.backend in self.BACKENDS:
            return [self.backend] + [b for b in self.BACKENDS if b != self.backend]
        return self.BACKENDS
    
    # =========================================================================
    # Mobile API Backend (primary - richest data, no browser)
    # =========================================================================
    
    async def _scrape_mobile(self, shortcode: str, url: str) -> SocialPost:
        """Scrape post via mobile API."""
        endpoint = f"{self.MOBILE_API_BASE}/media/{shortcode}/info/"
        headers = self._get_headers(mobile=True)
        
        text, resp = await self.client.get(endpoint, engine=self.platform, extra_headers=headers)
        if resp.status_code == 429:
            raise RateLimitError("instagram")
        resp.raise_for_status()
        
        data = resp.json()
        items = data.get("items", [])
        if not items:
            raise ValueError("Post not found via mobile API")
        
        return self._normalize_mobile_item(items[0], url)
    
    async def _scrape_profile_mobile(self, username: str) -> SocialProfile:
        """Scrape profile via mobile API."""
        endpoint = f"{self.MOBILE_API_BASE}/users/web_profile_info/?username={username}"
        headers = self._get_headers(mobile=True)
        
        text, resp = await self.client.get(endpoint, engine=self.platform, extra_headers=headers)
        if resp.status_code == 404:
            raise ValueError("Profile not found")
        resp.raise_for_status()
        
        data = resp.json()
        user = data.get("data", {}).get("user", {})
        if not user:
            raise ValueError("Profile not found")
        
        return self._normalize_profile(user, username)
    
    async def _get_feed_mobile(self, username: str, limit: int) -> List[SocialPost]:
        """Get user feed via mobile API with pagination."""
        # First get user ID
        profile = await self._scrape_profile_mobile(username)
        user_id = self._profile_data(profile).get("id")
        if not user_id:
            raise ValueError("Could not get user ID")
        
        all_posts = []
        max_id = None
        
        while len(all_posts) < limit:
            endpoint = f"{self.MOBILE_API_BASE}/feed/user/{user_id}/"
            params = {"count": min(12, limit - len(all_posts))}
            if max_id:
                params["max_id"] = max_id
            
            headers = self._get_headers(mobile=True)
            text, resp = await self.client.get(endpoint, engine=self.platform, params=params, extra_headers=headers)
            
            if resp.status_code == 429:
                raise RateLimitError("instagram")
            resp.raise_for_status()
            
            data = resp.json()
            items = data.get("items", [])
            
            for item in items:
                if len(all_posts) >= limit:
                    break
                post_url = f"https://instagram.com/p/{item.get('code', '')}"
                all_posts.append(self._normalize_mobile_item(item, post_url))
            
            max_id = data.get("next_max_id")
            if not max_id or not items:
                break
        
        return all_posts
    
    async def _get_comments_mobile(self, shortcode: str, limit: int) -> List[Dict[str, Any]]:
        """Get comments via mobile API with pagination."""
        endpoint = f"{self.MOBILE_API_BASE}/media/{shortcode}/comments/"
        headers = self._get_headers(mobile=True)
        
        all_comments = []
        max_id = None
        
        while len(all_comments) < limit:
            params = {"count": min(20, limit - len(all_comments))}
            if max_id:
                params["max_id"] = max_id
            
            text, resp = await self.client.get(endpoint, engine=self.platform, params=params, extra_headers=headers)
            
            if resp.status_code == 429:
                raise RateLimitError("instagram")
            resp.raise_for_status()
            
            data = resp.json()
            comments = data.get("comments", [])
            
            for c in comments:
                if len(all_comments) >= limit:
                    break
                all_comments.append({
                    "id": c.get("pk"),
                    "author": c.get("user", {}).get("username", ""),
                    "text": c.get("text", ""),
                    "likes": c.get("comment_like_count"),
                    "timestamp": c.get("created_at"),
                    "has_privately_liked": c.get("has_privately_liked", False),
                    "replies": c.get("child_comment_count", 0),
                })
            
            max_id = data.get("next_max_id")
            if not max_id or not comments:
                break
        
        return all_comments
    
    async def _search_mobile(self, query: str, limit: int) -> List[SocialPost]:
        """Search via mobile API."""
        endpoint = f"{self.MOBILE_API_BASE}/fbsearch/web/"
        params = {"query": query, "context": "blended", "count": limit}
        headers = self._get_headers(mobile=True)
        
        text, resp = await self.client.get(endpoint, engine=self.platform, params=params, extra_headers=headers)
        if resp.status_code != 200:
            return []
        
        data = resp.json()
        results = []
        
        for user in data.get("users", [])[:limit]:
            user_info = user.get("user", {})
            if user_info.get("username"):
                try:
                    posts = await self._get_feed_mobile(user_info["username"], 1)
                    results.extend(posts)
                except Exception:
                    continue
        
        return results
    
    @staticmethod
    def _bot_headers() -> Dict[str, str]:
        return {
            "User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
            "Accept-Language": "en-US,en;q=0.9",
        }

    @staticmethod
    def _parse_meta(html: str) -> Dict[str, str]:
        import html as _html
        data: Dict[str, str] = {}
        for tag in re.findall(r"<meta\b[^>]*>", html, re.IGNORECASE):
            attrs: Dict[str, str] = {}
            for m in re.finditer(r'([\w:-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', tag):
                attrs[m.group(1).lower()] = _html.unescape(m.group(2) or m.group(3) or "")
            key = attrs.get("property") or attrs.get("name")
            content = attrs.get("content", "")
            if key and content:
                data.setdefault(key.lower(), content)
        return data

    async def _scrape_post_bot_html(self, shortcode: str, url: str) -> SocialPost:
        """Parse public post OG meta served to crawl/mobile user agents."""
        page_url = f"https://www.instagram.com/p/{shortcode}/"
        html = await self._fetch_html(
            page_url, engine=f"{self.platform}:web", headers=self._bot_headers()
        )
        meta = self._parse_meta(html)
        desc = meta.get("og:description") or meta.get("description") or ""
        title = meta.get("og:title") or ""
        if not desc and not title:
            raise ValueError("Could not extract post metadata")
        if "httpErrorPage" in html and not meta.get("og:image"):
            raise ValueError("Error page returned")

        likes = comments = None
        m = re.search(r"([\d.,]+[KMB]?)\s+likes?", desc, re.IGNORECASE)
        if m:
            likes = normalize_number(m.group(1))
        m = re.search(r"([\d.,]+[KMB]?)\s+comments?", desc, re.IGNORECASE)
        if m:
            comments = normalize_number(m.group(1))

        author_username = ""
        date_text = ""
        caption = desc
        m = re.search(
            r"-\s+([A-Za-z0-9_.]+)\s+on\s+([^:]+):\s*(.*)$", desc, re.DOTALL
        )
        if m:
            author_username = m.group(1)
            date_text = m.group(2).strip()
            caption = m.group(3).strip().strip('"').strip()
        if not caption:
            caption = title

        og_url = meta.get("og:url", "")
        if not author_username and og_url:
            m = re.search(r"instagram\.com/([^/]+)/p/", og_url)
            if m and m.group(1) not in ("p", "reel"):
                author_username = m.group(1)

        display_name = ""
        m = re.match(r"(.+?)\s+on Instagram:", title)
        if m:
            display_name = m.group(1).strip()
        if display_name.startswith("Instagram\u2019s @"):
            display_name = display_name[len("Instagram\u2019s @"):].strip()
        elif display_name.startswith("Instagram's @"):
            display_name = display_name[len("Instagram's @"):].strip()

        author: Dict[str, Any] = {
            "username": author_username,
            "display_name": display_name or author_username,
            "profile_url": (
                f"https://www.instagram.com/{author_username}/" if author_username else ""
            ),
        }
        timestamp = None
        if date_text:
            try:
                from datetime import datetime
                timestamp = datetime.strptime(date_text, "%B %d, %Y").strftime("%Y-%m-%dT00:00:00Z")
            except Exception:
                timestamp = None

        image = meta.get("og:image", "")
        media = [{"type": "image", "url": image}] if image else []
        return build_post(
            platform="instagram",
            post_type="post",
            url=og_url or url,
            id=shortcode,
            shortcode=shortcode,
            text=caption,
            timestamp=timestamp,
            author=author,
            engagement={"likes": likes, "comments": comments},
            media=media,
        )

    async def _scrape_post_embed(self, shortcode: str, url: str) -> SocialPost:
        """Try public embed page metadata."""
        embed_url = f"https://www.instagram.com/p/{shortcode}/embed/captioned/"
        html = await self._fetch_html(embed_url, engine=f"{self.platform}:embed", headers=self._bot_headers())
        meta = self._parse_meta(html)
        desc = meta.get("og:description") or meta.get("description") or ""
        if not desc or "httpErrorPage" in html:
            raise ValueError("Embed page did not expose post metadata")
        author_name = meta.get("og:title", "").replace(" on Instagram", "").strip()
        image = meta.get("og:image", "")
        media = [{"type": "image", "url": image}] if image else []
        return build_post(
            platform="instagram",
            post_type="post",
            url=url,
            id=shortcode,
            shortcode=shortcode,
            text=desc,
            timestamp=None,
            author={"username": "", "display_name": author_name},
            engagement={},
            media=media,
        )

    async def _scrape_profile_bot_html(self, username: str) -> SocialProfile:
        """Parse public profile OG meta served to crawl/mobile user agents."""
        url = f"https://www.instagram.com/{username}/"
        html = await self._fetch_html(
            url, engine=f"{self.platform}:web", headers=self._bot_headers()
        )
        meta = self._parse_meta(html)
        title = meta.get("og:title", "")
        description = meta.get("description") or meta.get("og:description", "")
        if not title or "Login" in title or not description:
            raise ValueError("Could not extract profile metadata")
        if "httpErrorPage" in html and not meta.get("og:title"):
            raise ValueError("Error page returned")

        display_name = re.sub(r"\s*\(@.*$", "", title).replace(" • Instagram photos and videos", "").strip()
        followers = following = posts = None
        m = re.search(r"([\d.,]+[KMB]?)\s+Followers", description, re.IGNORECASE)
        if m:
            followers = normalize_number(m.group(1))
        m = re.search(r"([\d.,]+[KMB]?)\s+Following", description, re.IGNORECASE)
        if m:
            following = normalize_number(m.group(1))
        m = re.search(r"([\d.,]+[KMB]?)\s+Posts", description, re.IGNORECASE)
        if m:
            posts = normalize_number(m.group(1))
        bio = ""
        m = re.search(r'on Instagram:\s*"(.*)"\s*$', description, re.DOTALL)
        if m:
            bio = m.group(1).strip()

        author = {
            "username": username,
            "display_name": display_name or username,
            "avatar": meta.get("og:image", ""),
            "verified": False,
            "followers": followers,
            "following": following,
            "posts_count": posts,
            "bio": bio,
            "profile_url": url,
        }
        return build_profile(
            platform="instagram",
            username=username,
            url=url,
            profile_data={"author": author, "engagement": {}},
        )

    def _normalize_mobile_item(self, item: Dict[str, Any], url: str) -> SocialPost:
        """Normalize mobile API item."""
        user = item.get("user", {})
        
        author = {
            "username": user.get("username", ""),
            "display_name": user.get("full_name", ""),
            "avatar": user.get("profile_pic_url", ""),
            "verified": user.get("is_verified", False),
            "followers": None,
        }
        
        engagement = {
            "likes": item.get("like_count"),
            "comments": item.get("comment_count"),
            "views": item.get("play_count"),
            "saves": item.get("save_count"),
        }
        
        media = []
        media_type = item.get("media_type", 1)
        
        if media_type == 2:  # Video
            video_url = item.get("video_url", "")
            media.append({
                "type": "video",
                "url": video_url,
                "thumbnail": item.get("image_versions2", {}).get("candidates", [{}])[0].get("url", ""),
                "duration": item.get("video_duration"),
                "width": item.get("original_width"),
                "height": item.get("original_height"),
            })
        elif media_type == 8:  # Carousel
            for sub_media in item.get("carousel_media", []):
                sub_type = sub_media.get("media_type", 1)
                if sub_type == 2:
                    media.append({
                        "type": "video",
                        "url": sub_media.get("video_url", ""),
                        "thumbnail": sub_media.get("image_versions2", {}).get("candidates", [{}])[0].get("url", ""),
                        "duration": sub_media.get("video_duration"),
                    })
                else:
                    candidates = sub_media.get("image_versions2", {}).get("candidates", [])
                    if candidates:
                        media.append({"type": "image", "url": candidates[0].get("url", "")})
        else:  # Photo
            candidates = item.get("image_versions2", {}).get("candidates", [])
            if candidates:
                media.append({
                    "type": "image",
                    "url": candidates[0].get("url", ""),
                    "width": item.get("original_width"),
                    "height": item.get("original_height"),
                })
        
        caption = item.get("caption", {})
        caption_text = caption.get("text", "") if isinstance(caption, dict) else ""
        
        hashtags = re.findall(r"#(\w+)", caption_text)
        mentions = re.findall(r"@(\w+)", caption_text)
        
        location = item.get("location", {})
        location_name = location.get("name", "") if isinstance(location, dict) else ""
        
        return build_post(
            platform="instagram",
            post_type="reel" if media_type == 2 else ("carousel" if media_type == 8 else "post"),
            url=url,
            id=str(item.get("pk", "")),
            shortcode=item.get("code", ""),
            text=caption_text,
            timestamp=item.get("taken_at"),
            author=author,
            engagement=engagement,
            media=media,
            tags=hashtags,
            mentions=mentions,
            location=location_name,
        )
    
    # =========================================================================
    # GraphQL Backend
    # =========================================================================
    
    async def _graphql_request(self, query_hash: str, variables: Dict[str, Any]) -> Dict[str, Any]:
        params = {
            "query_hash": query_hash,
            "variables": json.dumps(variables),
        }
        headers = self._get_headers()
        text, resp = await self.client.get(self.GRAPHQL_URL, engine=self.platform, params=params, extra_headers=headers)
        if resp.status_code == 429:
            raise RateLimitError("instagram")
        resp.raise_for_status()
        return resp.json()
    
    async def _scrape_graphql(self, shortcode: str, url: str) -> SocialPost:
        await self._ensure_query_hashes()
        variables = {"shortcode": shortcode}
        data = await self._graphql_request(self.QUERY_HASHES["post"], variables)
        
        post = data.get("data", {}).get("xdt_shortcode_media", {})
        if not post:
            raise ValueError("Post not found")
        
        return self._normalize_graphql_post(post, url)
    
    async def _scrape_profile_graphql(self, username: str) -> SocialProfile:
        await self._ensure_query_hashes()
        variables = {"username": username}
        data = await self._graphql_request(self.QUERY_HASHES["profile"], variables)
        
        user = data.get("data", {}).get("user", {})
        if not user:
            raise ValueError("Profile not found")
        
        return self._normalize_profile(user, username)
    
    async def _get_feed_graphql(self, username: str, limit: int) -> List[SocialPost]:
        """Get feed via GraphQL with pagination."""
        profile = await self._scrape_profile_graphql(username)
        user_id = self._profile_data(profile).get("id")
        if not user_id:
            raise ValueError("Could not get user ID")
        
        await self._ensure_query_hashes()
        
        all_posts = []
        cursor = None
        
        while len(all_posts) < limit:
            variables = {
                "id": user_id,
                "first": min(12, limit - len(all_posts)),
            }
            if cursor:
                variables["after"] = cursor
            
            data = await self._graphql_request(self.QUERY_HASHES["user_posts"], variables)
            
            edges = data.get("data", {}).get("user", {}).get("edge_owner_to_timeline_media", {}).get("edges", [])
            
            for edge in edges:
                if len(all_posts) >= limit:
                    break
                node = edge.get("node", {})
                shortcode = node.get("shortcode", "")
                post_url = f"https://instagram.com/p/{shortcode}"
                all_posts.append(self._normalize_graphql_post(node, post_url))
            
            page_info = data.get("data", {}).get("user", {}).get("edge_owner_to_timeline_media", {}).get("page_info", {})
            cursor = page_info.get("end_cursor") if page_info.get("has_next_page") else None
            if not cursor:
                break
        
        return all_posts
    
    async def _get_comments_graphql(self, shortcode: str, limit: int) -> List[Dict[str, Any]]:
        """Get comments via GraphQL."""
        await self._ensure_query_hashes()
        variables = {"shortcode": shortcode, "first": min(50, limit)}
        
        data = await self._graphql_request(self.QUERY_HASHES["comments"], variables)
        
        edges = data.get("data", {}).get("shortcode_media", {}).get("edge_media_to_comment", {}).get("edges", [])
        
        comments = []
        for edge in edges[:limit]:
            node = edge.get("node", {})
            comments.append({
                "id": node.get("id"),
                "author": node.get("owner", {}).get("username", ""),
                "text": node.get("text", ""),
                "likes": node.get("edge_liked_by", {}).get("count"),
                "timestamp": node.get("created_at"),
            })
        
        return comments
    
    def _normalize_graphql_post(self, data: Dict[str, Any], url: str) -> SocialPost:
        """Normalize GraphQL post data."""
        owner = data.get("owner", {})
        
        author = {
            "username": owner.get("username", ""),
            "display_name": owner.get("full_name", ""),
            "avatar": owner.get("profile_pic_url", ""),
            "verified": owner.get("is_verified", False),
            "followers": owner.get("edge_followed_by", {}).get("count"),
        }
        
        engagement = {
            "likes": data.get("edge_media_preview_like", {}).get("count"),
            "comments": data.get("edge_media_to_comment", {}).get("count"),
        }
        
        media = []
        if data.get("is_video"):
            media.append({
                "type": "video",
                "url": data.get("video_url", ""),
                "thumbnail": data.get("display_url", ""),
                "duration": data.get("video_duration"),
            })
        else:
            media.append({
                "type": "image",
                "url": data.get("display_url", ""),
                "thumbnail": data.get("thumbnail_url", ""),
            })
        
        for edge in data.get("edge_sidecar_to_children", {}).get("edges", []):
            node = edge.get("node", {})
            if node.get("display_url"):
                media.append({
                    "type": "video" if node.get("is_video") else "image",
                    "url": node.get("video_url", "") or node.get("display_url", ""),
                    "thumbnail": node.get("display_url", ""),
                })
        
        caption_edges = data.get("edge_media_to_caption", {}).get("edges", [])
        caption = caption_edges[0].get("node", {}).get("text", "") if caption_edges else ""
        
        return build_post(
            platform="instagram",
            post_type="reel" if data.get("is_video") else "post",
            url=url,
            id=data.get("shortcode", ""),
            text=caption,
            timestamp=data.get("taken_at_timestamp"),
            author=author,
            engagement=engagement,
            media=media,
        )
    
    # =========================================================================
    # Profile normalization
    # =========================================================================
    
    def _normalize_profile(self, data: Dict[str, Any], username: str) -> SocialProfile:
        author = {
            "username": data.get("username", username),
            "display_name": data.get("full_name", ""),
            "avatar": data.get("profile_pic_url_hd", "") or data.get("profile_pic_url", ""),
            "verified": data.get("is_verified", False),
            "followers": data.get("edge_followed_by", {}).get("count"),
            "following": data.get("edge_follow", {}).get("count"),
            "posts_count": data.get("edge_owner_to_timeline_media", {}).get("count"),
            "bio": data.get("biography", ""),
            "location": "",
            "joined_date": None,
            "profile_url": f"https://instagram.com/{username}",
        }
        
        return build_profile(
            platform="instagram",
            username=username,
            url=f"https://instagram.com/{username}",
            profile_data={"author": author, "engagement": {}, "id": data.get("id")},
        )
    
    # =========================================================================
    # Playwright Backend
    # =========================================================================
    
    async def _scrape_playwright(self, url: str) -> SocialPost:
        if not self.settings.get("scraping.browser_fallback", True):
            raise ValueError("Browser fallback disabled")
        from jiro.browser import get_browser_page

        async with get_browser_page() as page:
            await page.goto(url, wait_until="networkidle", timeout=30000)
            await page.wait_for_selector('article', timeout=10000)
            
            data = await page.evaluate("""() => {
                const desc = document.querySelector('h1')?.innerText || '';
                const author = document.querySelector('header a')?.innerText || '';
                const authorHandle = document.querySelector('header a[href^="/"]')?.href?.split('/').pop() || '';
                const likes = document.querySelector('article section span')?.innerText || '0';
                const img = document.querySelector('article img[src*="instagram"]')?.src || '';
                
                return {desc, author, authorHandle, likes, img};
            }""")
            
            return build_post(
                platform="instagram",
                post_type="post",
                url=url,
                id=url.split("/")[-1],
                text=data.get("desc", ""),
                timestamp=None,
                author={"username": data.get("authorHandle", ""), "display_name": data.get("author", "")},
                engagement={"likes": normalize_number(data.get("likes"))},
                media=[{"type": "image", "url": data.get("img", "")}] if data.get("img") else [],
            )
    
    async def _scrape_profile_playwright(self, username: str) -> SocialProfile:
        if not self.settings.get("scraping.browser_fallback", True):
            raise ValueError("Browser fallback disabled")
        from jiro.browser import get_browser_page

        async with get_browser_page() as page:
            await page.goto(f"https://instagram.com/{username}", wait_until="networkidle", timeout=30000)
            
            data = await page.evaluate("""() => {
                const name = document.querySelector('header section h2')?.innerText || '';
                const bio = document.querySelector('header section div span')?.innerText || '';
                const followers = document.querySelector('header section ul li:nth-child(1) span span')?.innerText || '0';
                const following = document.querySelector('header section ul li:nth-child(2) span span')?.innerText || '0';
                const posts = document.querySelector('header section ul li:nth-child(3) span span')?.innerText || '0';
                const avatar = document.querySelector('header img[alt*="profile"]')?.src || '';
                const verified = !!document.querySelector('header svg[aria-label="Verified"]');
                
                return {name, bio, followers, following, posts, avatar, verified};
            }""")
            
            return build_profile(
                platform="instagram",
                username=username,
                url=f"https://instagram.com/{username}",
                profile_data={"author": {
                    "username": username,
                    "display_name": data.get("name", ""),
                    "avatar": data.get("avatar", ""),
                    "verified": data.get("verified", False),
                    "followers": normalize_number(data.get("followers")),
                    "following": normalize_number(data.get("following")),
                    "posts_count": normalize_number(data.get("posts")),
                    "bio": data.get("bio", ""),
                }, "engagement": {}},
            )
    
    async def _get_feed_playwright(self, username: str, limit: int) -> List[SocialPost]:
        if not self.settings.get("scraping.browser_fallback", True):
            return []
        from jiro.browser import get_browser_page

        async with get_browser_page() as page:
            await page.goto(f"https://instagram.com/{username}", wait_until="networkidle", timeout=30000)
            await page.wait_for_selector('article a[href*="/p/"]', timeout=10000)
            
            posts = []
            while len(posts) < limit:
                links = await page.query_selector_all('article a[href*="/p/"]')
                for link in links[len(posts):]:
                    try:
                        href = await link.get_attribute("href")
                        if href and href not in posts:
                            posts.append(href)
                            if len(posts) >= limit:
                                break
                    except Exception:
                        continue
                
                if len(posts) >= limit:
                    break
                
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await asyncio.sleep(2)
            
            results = []
            for post_path in posts[:limit]:
                try:
                    post_url = f"https://instagram.com{post_path}"
                    results.append(await self._scrape_playwright(post_url))
                except Exception:
                    continue
            
            return results
    
    async def _search_web(self, query: str, limit: int) -> List[SocialPost]:
        """Search via web endpoint."""
        url = "https://www.instagram.com/web/search/topsearch/"
        params = {"query": query, "context": "blended"}
        headers = self._get_headers()
        
        text, resp = await self.client.get(url, engine=self.platform, params=params, extra_headers=headers)
        data = resp.json()
        
        results = []
        for user in data.get("users", [])[:limit]:
            user_info = user.get("user", {})
            if user_info.get("username"):
                try:
                    posts = await self._get_feed_mobile(user_info["username"], 1)
                    results.extend(posts)
                except Exception:
                    continue
        
        return results
    
    # =========================================================================
    # URL parsing
    # =========================================================================
    
    def extract_identifier(self, url: str) -> Optional[str]:
        tag_match = re.search(r"instagram\.com/explore/tags/([^/?#]+)", url)
        if tag_match:
            return tag_match.group(1)
        shortcode = self._extract_shortcode(url)
        if shortcode:
            return shortcode
        match = re.search(r"instagram\.com/([^/?#]+)", url)
        if match:
            return match.group(1)
        return None
    
    def _extract_shortcode(self, url: str) -> Optional[str]:
        patterns = [
            r"instagram\.com/p/([^/?]+)",
            r"instagram\.com/reel/([^/?]+)",
            r"instagram\.com/tv/([^/?]+)",
            r"instagr\.am/p/([^/?]+)",
        ]
        for pattern in patterns:
            match = re.search(pattern, url)
            if match:
                return match.group(1)
        return None


registry.register(InstagramScraper)
