"""Pinterest scraper using JSON-LD structured data extraction."""

from __future__ import annotations

import html as _html
import json
import re
from typing import Any, Dict, Iterator, List, Optional
from urllib.parse import quote_plus

from jiro.scraping.social.base import BaseSocialScraper, SocialPost, SocialProfile, registry
from jiro.scraping.social.normalizer import build_post, build_profile, normalize_number
from jiro.log import get_logger

log = get_logger("jiro.scraping.social.pinterest")


class PinterestScraper(BaseSocialScraper):
    """Pinterest scraper using JSON-LD structured data extraction."""
    
    platform = "pinterest"
    url_patterns = [
        "pinterest.com",
        "pin.it",
    ]
    supported_actions = ["pin", "profile", "board", "search"]
    rate_limit_rpm = 60
    requires_auth = False
    
    async def scrape_post(self, url: str) -> SocialPost:
        """Scrape a Pinterest pin."""
        pin_id = self._extract_pin_id(url)
        if not pin_id:
            # Try extracting from URL directly
            html = await self._fetch_html(url)
            return self._extract_pin_from_html(html, url)
        
        # Try API first for better data
        try:
            return await self._scrape_pin_api(pin_id, url)
        except Exception:
            log.debug("silenced fallback", exc_info=True)
        
        # Fallback to HTML parsing
        html = await self._fetch_html(url)
        return self._extract_pin_from_html(html, url)
    
    async def scrape_profile(self, username: str) -> SocialProfile:
        """Scrape a Pinterest profile."""
        username = username.lstrip("@")
        
        url = f"https://www.pinterest.com/{username}/"
        html = await self._fetch_html(url, engine=f"{self.platform}:web")
        return self._extract_profile_from_html(html, url)
    
    async def scrape_board(self, username: str, board_slug: str) -> List[SocialPost]:
        """Scrape pins from a board."""
        url = f"https://www.pinterest.com/{username}/{board_slug}/"
        html = await self._fetch_html(url, engine=f"{self.platform}:web")
        pins = self._extract_board_pins(html, username, board_slug)
        if pins:
            return pins
        return await self._web_search_posts(
            f"{username} {board_slug}", 10, site="pinterest.com", url_must_contain="/pin/"
        )
    
    async def search(self, query: str, limit: int = 25) -> List[SocialPost]:
        """Search Pinterest pins."""
        html = ""
        try:
            url = f"https://www.pinterest.com/search/pins/?q={quote_plus(query)}"
            html = await self._fetch_html(url, engine=f"{self.platform}:web")
            results = self._extract_search_results(html, query, limit)
            if results:
                return results
            results = await self._search_resource(query, limit, html)
            if results:
                return results
        except Exception as exc:
            log.debug("Pinterest web search failed: %s", exc)
        return await self._web_search_posts(
            query, limit, site="pinterest.com", url_must_contain="/pin/"
        )

    async def _search_resource(
        self, query: str, limit: int, html: str
    ) -> List[SocialPost]:
        """Query Pinterest's BaseSearchResource API using page cookies.

        The public search page no longer embeds pins in __PWS_INITIAL_PROPS__;
        the grid is fetched client-side from BaseSearchResource using the
        session cookies set by the page and the X-APP-VERSION header.
        """
        match = re.search(r'"appVersion":"([^"]+)"', html or "")
        app_version = match.group(1) if match else "ac34d57"
        page_size = min(max(limit, 1), 25)
        payload = {
            "options": {
                "query": query,
                "scope": "pins",
                "rs": "rs",
                "page_size": page_size,
            },
            "context": {},
        }
        source_url = f"/search/pins/?q={quote_plus(query)}&rs=rs"
        params = {"source_url": source_url, "data": json.dumps(payload)}
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/javascript, */*, q=0.01",
            "Accept-Language": "en-US,en;q=0.9",
            "X-Requested-With": "XMLHttpRequest",
            "X-Pinterest-AppState": "active",
            "X-Pinterest-PWS-Handler": "www/search/[scope].js",
            "X-APP-VERSION": app_version,
            "Referer": f"https://www.pinterest.com/search/pins/?q={quote_plus(query)}",
            "Origin": "https://www.pinterest.com",
        }
        text, resp = await self.client.get("https://www.pinterest.com/resource/BaseSearchResource/get/", engine=f"{self.platform}:web",
            params=params,
            extra_headers=headers,
        )
        try:
            body = json.loads(text) if isinstance(text, str) else text
        except (TypeError, ValueError):
            return []
        data = ((body or {}).get("resource_response") or {}).get("data") or {}
        items = data.get("results") or []
        results: List[SocialPost] = []
        for item in items:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            pin_id = str(item.get("id"))
            pin_url = f"https://www.pinterest.com/pin/{pin_id}/"
            try:
                results.append(self._normalize_pin_data(item, pin_url))
            except Exception:
                log.debug("Pinterest resource pin normalize failed", exc_info=True)
                continue
            if len(results) >= limit:
                break
        return results
    
    async def scrape_timeline(self, username: str, limit: int = 20) -> List[SocialPost]:
        """Recent pins from a profile page (public web search fallback)."""
        try:
            url = f"https://www.pinterest.com/{username}/"
            html = await self._fetch_html(url, engine=f"{self.platform}:web")
            pins = self._pins_from_pws(html, limit)
            if pins:
                return pins[:limit]
        except Exception as exc:
            log.debug("Pinterest profile pins failed: %s", exc)
        return await self._web_search_posts(
            username, limit, site="pinterest.com", url_must_contain="/pin/"
        )
    
    def _extract_pin_id(self, url: str) -> Optional[str]:
        """Extract pin ID from Pinterest URL."""
        patterns = [
            r"pinterest\.com/pin/(\d+)",
            r"pin\.it/([\w]+)",
            r"pinterest\.com/[\w-]+/(\d+)",  # board pin
        ]
        for pattern in patterns:
            match = re.search(pattern, url)
            if match:
                return match.group(1)
        return None
    
    async def _scrape_pin_api(self, pin_id: str, url: str) -> SocialPost:
        """Scrape pin via Pinterest API (unofficial)."""
        api_url = f"https://www.pinterest.com/resource/PinResource/get/?source_url=%2Fpin%2F{pin_id}%2F&data=%7B%22options%22%3A%7B%22pin_id%22%3A%22{pin_id}%22%2C%22field_set_key%22%3A%22unauth_react%22%7D%2C%22context%22%3A%7B%7D%7D"
        
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "X-Requested-With": "XMLHttpRequest",
        }
        
        text, resp = await self.client.get(api_url, engine=self.platform, extra_headers=headers)
        data = resp.json()
        
        pin_data = data.get("resource_response", {}).get("data", {})
        if not pin_data:
            raise ValueError("Pin not found via API")
        
        return self._normalize_pin_api(pin_data, url)
    
    def _normalize_pin_api(self, data: Dict[str, Any], url: str) -> SocialPost:
        """Normalize pin from API response."""
        # Pinterest API returns complex nested data
        # Extract key fields
        pin_id = data.get("id", "")
        title = data.get("title", "") or data.get("rich_summary", {}).get("display_description", "")
        description = data.get("description", "") or data.get("closeup_unified_description", "")
        text = title or description
        
        # Author info
        creator = data.get("creator", {}) or data.get("owner", {})
        author = {
            "username": creator.get("username", ""),
            "display_name": creator.get("full_name", "") or creator.get("username", ""),
            "avatar": creator.get("image_xlarge_url", "") or creator.get("profile_image", ""),
            "verified": creator.get("verified_identity", False),
            "followers": creator.get("follower_count"),
        }
        
        # Engagement
        engagement = {
            "likes": data.get("like_count"),
            "comments": data.get("comment_count"),
            "saves": data.get("repin_count"),
        }
        
        # Media
        media = []
        images = data.get("images", {})
        if images:
            orig = images.get("orig", {})
            if orig.get("url"):
                media.append({
                    "type": "image",
                    "url": orig["url"],
                    "width": orig.get("width"),
                    "height": orig.get("height"),
                })
        
        videos = data.get("videos", {})
        if videos:
            video_list = videos.get("video_list", {})
            for key, video in video_list.items():
                if video.get("url"):
                    media.append({
                        "type": "video",
                        "url": video["url"],
                        "width": video.get("width"),
                        "height": video.get("height"),
                        "duration": video.get("duration"),
                    })
        
        return build_post(
            platform="pinterest",
            post_type="pin",
            url=url,
            id=str(pin_id),
            text=text,
            timestamp=data.get("created_at"),
            author=author,
            engagement=engagement,
            media=media,
        )
    
    @staticmethod
    def _extract_initial_props(html: str) -> Dict[str, Any]:
        """Parse Pinterest's __PWS_INITIAL_PROPS__ JSON blob."""
        match = re.search(
            r'<script[^>]*id=["\']__PWS_INITIAL_PROPS__["\'][^>]*>(.*?)</script>',
            html,
            re.DOTALL | re.IGNORECASE,
        )
        if not match:
            return {}
        try:
            data = json.loads(match.group(1))
            return data if isinstance(data, dict) else {}
        except (json.JSONDecodeError, TypeError):
            return {}

    @classmethod
    def _walk_dicts(cls, value: Any) -> Iterator[Dict[str, Any]]:
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from cls._walk_dicts(child)
        elif isinstance(value, list):
            for child in value:
                yield from cls._walk_dicts(child)

    def _pins_from_pws(self, html: str, limit: int = 25) -> List[SocialPost]:
        """Collect full pin objects from the Redux store/resources."""
        props = self._extract_initial_props(html)
        state = props.get("initialReduxState", {}) if props else {}
        candidates: List[Dict[str, Any]] = []
        seen = set()

        def add(obj: Any) -> None:
            if not isinstance(obj, dict):
                return
            pin_id = str(obj.get("id") or "")
            if not pin_id or pin_id in seen:
                return
            if not any(k in obj for k in ("title", "description", "grid_title", "images", "rich_summary")):
                return
            seen.add(pin_id)
            candidates.append(obj)

        pins = state.get("pins", {})
        if isinstance(pins, dict):
            for obj in pins.values():
                add(obj)
        elif isinstance(pins, list):
            for obj in pins:
                add(obj)

        resources = state.get("resources", {})
        if isinstance(resources, dict):
            for resource in resources.values():
                if isinstance(resource, dict):
                    for entry in resource.values():
                        data = entry.get("data") if isinstance(entry, dict) else None
                        if isinstance(data, dict):
                            add(data)
                            # Resource payloads sometimes nest the pin list.
                            for child in self._walk_dicts(data):
                                if child is not data:
                                    add(child)
                elif isinstance(resource, list):
                    for entry in resource:
                        data = entry.get("data") if isinstance(entry, dict) else None
                        if isinstance(data, dict):
                            add(data)

        # Also walk the whole props tree for pin-shaped objects as a last resort.
        if not candidates:
            for obj in self._walk_dicts(props):
                add(obj)
                if len(candidates) >= limit:
                    break

        results: List[SocialPost] = []
        for obj in candidates[:limit]:
            pin_id = str(obj.get("id"))
            pin_url = obj.get("link") or obj.get("url") or ""
            if not pin_url or "/pin/" not in pin_url:
                pin_url = f"https://www.pinterest.com/pin/{pin_id}/"
            try:
                results.append(self._normalize_pin_data(obj, pin_url))
            except Exception:
                log.debug("Pinterest PWS pin normalize failed", exc_info=True)
        return results

    def _extract_pin_from_html(self, html: str, url: str) -> SocialPost:
        """Extract pin data from PWS JSON, JSON-LD, or meta tags."""
        pin_id = self._extract_pin_id(url) or ""

        props = self._extract_initial_props(html)
        state = props.get("initialReduxState", {}) if props else {}
        pin_obj = None
        pins = state.get("pins", {})
        if isinstance(pins, dict):
            if pin_id and pin_id in pins:
                pin_obj = pins[pin_id]
            elif pins:
                pin_obj = next(iter(pins.values()))
        if not isinstance(pin_obj, dict):
            pin_obj = None
        if pin_obj:
            return self._normalize_pin_data(pin_obj, url)

        json_ld_data = self._extract_json_ld(html)
        pin_data = None
        for data in json_ld_data:
            if not isinstance(data, dict):
                continue
            candidates = [data] + (data.get("@graph") if isinstance(data.get("@graph"), list) else [])
            for candidate in candidates:
                if not isinstance(candidate, dict):
                    continue
                types = candidate.get("@type", [])
                if isinstance(types, str):
                    types = [types]
                if any(t in types for t in ("ImageObject", "Product", "SocialMediaPosting", "Article")):
                    pin_data = candidate
                    break
            if pin_data:
                break
        
        if not pin_data:
            # Try meta tags
            pin_data = self._extract_meta_tags(html)
        
        if not pin_data:
            raise ValueError("Could not extract pin data from Pinterest page")
        
        return self._normalize_pin_html(pin_data, url)

    def _normalize_pin_data(self, data: Dict[str, Any], url: str) -> SocialPost:
        """Normalize a full PWS/API pin object."""
        pin_id = str(data.get("id", "") or self._extract_pin_id(url) or "")
        title = data.get("title") or data.get("grid_title") or ""
        rich = data.get("rich_summary")
        rich_desc = rich.get("display_description", "") if isinstance(rich, dict) else ""
        description = (
            data.get("description")
            or data.get("closeup_unified_description")
            or rich_desc
            or ""
        )
        text = "\n".join(t for t in (title, description) if t and t != title) or title or description

        creator = data.get("pinner") or data.get("origin_pinner") or data.get("native_creator") or data.get("creator") or {}
        if not isinstance(creator, dict):
            creator = {}
        author = {
            "username": creator.get("username", ""),
            "display_name": creator.get("full_name", "") or creator.get("username", ""),
            "avatar": creator.get("image_xlarge_url", "") or creator.get("profile_image", "") or creator.get("image_small_url", ""),
            "verified": bool(creator.get("verified_identity", False)),
            "followers": creator.get("follower_count"),
        }

        agg = data.get("aggregated_pin_data") if isinstance(data.get("aggregated_pin_data"), dict) else {}
        stats = agg.get("aggregated_stats", {}) if isinstance(agg.get("aggregated_stats"), dict) else {}
        engagement = {
            "likes": data.get("like_count"),
            "comments": data.get("comment_count") or agg.get("comment_count"),
            "saves": data.get("repin_count") or stats.get("saves"),
        }

        media = []
        images = data.get("images") if isinstance(data.get("images"), dict) else {}
        orig = images.get("orig") if isinstance(images.get("orig"), dict) else {}
        if orig.get("url"):
            media.append({
                "type": "image",
                "url": orig["url"],
                "width": orig.get("width"),
                "height": orig.get("height"),
            })
        else:
            for key in ("736x", "474x", "236x"):
                img = images.get(key)
                if isinstance(img, dict) and img.get("url"):
                    media.append({"type": "image", "url": img["url"], "width": img.get("width"), "height": img.get("height")})
                    break
        videos = data.get("videos") if isinstance(data.get("videos"), dict) else {}
        for video in (videos.get("video_list") or {}).values():
            if isinstance(video, dict) and video.get("url"):
                media.append({
                    "type": "video",
                    "url": video["url"],
                    "width": video.get("width"),
                    "height": video.get("height"),
                    "duration": video.get("duration"),
                })

        return build_post(
            platform="pinterest",
            post_type="pin",
            url=url,
            id=pin_id,
            text=text,
            timestamp=data.get("created_at") or data.get("created_at_utc") or data.get("created_at_iso"),
            author=author,
            engagement=engagement,
            media=media,
        )

    def _extract_profile_from_html(self, html: str, url: str) -> SocialProfile:
        """Extract profile data from HTML."""
        json_ld_data = self._extract_json_ld(html)
        
        profile_data = None
        for data in json_ld_data:
            if not isinstance(data, dict):
                continue
            candidates = [data] + (data.get("@graph") if isinstance(data.get("@graph"), list) else [])
            for candidate in candidates:
                if not isinstance(candidate, dict):
                    continue
                types = candidate.get("@type", [])
                if isinstance(types, str):
                    types = [types]
                if "ProfilePage" in types and isinstance(candidate.get("mainEntity"), dict):
                    profile_data = candidate["mainEntity"]
                    break
                if "Person" in types:
                    profile_data = candidate
                    break
            if profile_data:
                break
        
        if not profile_data:
            profile_data = self._extract_meta_tags(html)
        
        if not profile_data:
            # Last resort: PWS redux user state
            props = self._extract_initial_props(html)
            users = (props.get("initialReduxState") or {}).get("users", {})
            if isinstance(users, dict):
                for user in users.values():
                    if isinstance(user, dict) and (user.get("username") or user.get("full_name")):
                        profile_data = {
                            "name": user.get("full_name") or user.get("username"),
                            "description": user.get("about") or user.get("bio") or "",
                            "image": user.get("image_xlarge_url") or user.get("image_small_url") or "",
                            "interactionStatistic": {"userInteractionCount": user.get("follower_count")},
                        }
                        break
        
        if not profile_data:
            raise ValueError("Could not extract profile data from Pinterest page")
        
        return self._normalize_profile_html(profile_data, url)
    
    def _extract_board_pins(self, html: str, username: str, board_slug: str) -> List[SocialPost]:
        """Extract pins from a board page."""
        pins = self._pins_from_pws(html, 25)
        if pins:
            return pins

        json_ld_data = self._extract_json_ld(html)
        for data in json_ld_data:
            if not isinstance(data, dict):
                continue
            types = data.get("@type", [])
            if isinstance(types, str):
                types = [types]
            if "ItemList" in types and "itemListElement" in data:
                for item in data["itemListElement"]:
                    pin_url = item.get("url", "")
                    if pin_url:
                        try:
                            pins.append(self._normalize_pin_html(item.get("item", item), pin_url))
                        except Exception:
                            log.debug("silenced fallback", exc_info=True)
            elif "ImageObject" in types:
                try:
                    pins.append(self._normalize_pin_html(data, data.get("url", "")))
                except Exception:
                    log.debug("silenced fallback", exc_info=True)

        if not pins:
            # Pull pin links straight from the HTML.
            seen = set()
            for pin_id in re.findall(r'pinterest\.com/pin/(\d+)', html):
                if pin_id in seen:
                    continue
                seen.add(pin_id)
                pins.append(build_post(
                    platform="pinterest",
                    post_type="pin",
                    url=f"https://www.pinterest.com/pin/{pin_id}/",
                    id=pin_id,
                    text="",
                    timestamp=None,
                    author={"username": username},
                    engagement={},
                    media=[],
                ))
                if len(pins) >= 25:
                    break
        return pins
    
    def _extract_search_results(self, html: str, query: str, limit: int) -> List[SocialPost]:
        """Extract pins from search results."""
        pins = self._pins_from_pws(html, limit)
        if pins:
            return pins[:limit]

        json_ld_data = self._extract_json_ld(html)
        for data in json_ld_data:
            if isinstance(data, dict):
                types = data.get("@type", [])
                if isinstance(types, str):
                    types = [types]
                if "ItemList" in types and "itemListElement" in data:
                    for item in data["itemListElement"][:limit]:
                        try:
                            pins.append(self._normalize_pin_html(item.get("item", item), item.get("url", "")))
                        except Exception:
                            log.debug("silenced fallback", exc_info=True)
        return pins[:limit]
    
    def _extract_json_ld(self, html: str) -> List[Dict[str, Any]]:
        """Extract JSON-LD structured data from HTML."""
        results = []
        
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
        """Extract Open Graph and Pinterest meta tags (any attribute order)."""
        data: Dict[str, Any] = {}
        for tag in re.findall(r"<meta\b[^>]*>", html, re.IGNORECASE):
            attrs: Dict[str, str] = {}
            for m in re.finditer(r'([\w:-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', tag):
                attrs[m.group(1).lower()] = _html.unescape(m.group(2) or m.group(3) or "")
            key = attrs.get("property") or attrs.get("name")
            if not key:
                continue
            key = key.lower()
            content = attrs.get("content", "")
            if not content:
                continue
            if key.startswith(("og:", "pinterest:", "twitter:")):
                data.setdefault(key, content)
        # Normalize legacy pinterestapp:* keys.
        for key in list(data.keys()):
            if key.startswith("pinterestapp:"):
                data.setdefault("pinterest:" + key.split(":", 1)[1], data[key])
        return data
    
    def _normalize_pin_html(self, data: Dict[str, Any], url: str) -> SocialPost:
        """Normalize pin from HTML extraction (JSON-LD or meta tags)."""
        author_obj = data.get("author")
        if isinstance(author_obj, dict):
            username = author_obj.get("name", "") or author_obj.get("alternateName", "")
            display_name = author_obj.get("name", "")
            avatar = author_obj.get("image", "") if isinstance(author_obj.get("image"), str) else ""
        elif isinstance(author_obj, str):
            username = author_obj
            display_name = author_obj
            avatar = ""
        else:
            username = data.get("pinterest:username", "") or data.get("og:site_name", "")
            display_name = username
            avatar = ""
        if not username:
            see_also = data.get("og:see_also", "")
            m = re.search(r"pinterest\.com/([^/?#]+)/?$", see_also)
            if m:
                username = m.group(1)
                display_name = display_name or username

        author = {
            "username": username,
            "display_name": display_name,
            "avatar": avatar,
        }
        
        engagement = {
            "likes": normalize_number(data.get("interactionStatistic", {}).get("userInteractionCount")) if isinstance(data.get("interactionStatistic"), dict) else None,
            "saves": normalize_number(data.get("pinterest:repin_count")),
        }
        
        media = []
        image_val = data.get("image") or data.get("og:image")
        if image_val:
            images = image_val if isinstance(image_val, list) else [image_val]
            for img in images:
                img_url = img if isinstance(img, str) else img.get("url", "") or img.get("contentUrl", "")
                if img_url:
                    media.append({
                        "type": "image",
                        "url": img_url,
                        "width": img.get("width") if isinstance(img, dict) else None,
                        "height": img.get("height") if isinstance(img, dict) else None,
                    })
        
        title = data.get("headline", "") or data.get("name", "") or data.get("og:title", "")
        description = data.get("text", "") or data.get("description", "") or data.get("og:description", "") or data.get("pinterest:description", "")
        if title and description and title != description:
            text = f"{title}\n{description}"
        else:
            text = title or description
        
        pin_id = data.get("@id", "") or data.get("pinterest:pin_id", "") or self._extract_pin_id(url) or url.rstrip("/").split("/")[-1]
        if isinstance(pin_id, str) and "pin/" in pin_id:
            m = re.search(r"/pin/(\d+)", pin_id)
            if m:
                pin_id = m.group(1)
        
        return build_post(
            platform="pinterest",
            post_type="pin",
            url=url,
            id=str(pin_id),
            text=text,
            timestamp=data.get("datePublished") or data.get("dateCreated") or data.get("og:updated_time"),
            author=author,
            engagement=engagement,
            media=media,
        )
    
    def _normalize_profile_html(self, data: Dict[str, Any], url: str) -> SocialProfile:
        """Normalize profile from HTML extraction."""
        username = self.extract_identifier(url) or url.rstrip("/").split("/")[-1]
        image_val = data.get("image") or data.get("og:image", "")
        if isinstance(image_val, dict):
            avatar = image_val.get("contentUrl") or image_val.get("url") or ""
        elif isinstance(image_val, list) and image_val:
            first = image_val[0]
            avatar = first.get("contentUrl", "") if isinstance(first, dict) else str(first)
        else:
            avatar = image_val or ""
        interaction = data.get("interactionStatistic")
        if isinstance(interaction, list) and interaction:
            interaction = interaction[0]
        followers = None
        if isinstance(interaction, dict):
            followers = normalize_number(interaction.get("userInteractionCount"))
        
        author = {
            "username": username,
            "display_name": data.get("name", "") or data.get("og:title", "").replace(" on Pinterest", "") or username,
            "avatar": avatar,
            "verified": False,
            "followers": followers,
            "bio": data.get("description", "") or data.get("og:description", ""),
        }
        
        return build_profile(
            platform="pinterest",
            username=username,
            url=url,
            profile_data={"author": author, "engagement": {}, "id": data.get("@id", "") or data.get("identifier", "")},
        )
    
    def extract_identifier(self, url: str) -> Optional[str]:
        """Extract pin ID, username, or board from Pinterest URL."""
        pin_id = self._extract_pin_id(url)
        if pin_id:
            return pin_id
        
        # Profile: pinterest.com/username
        match = re.search(r"pinterest\.com/([^/?]+)/?$", url)
        if match:
            return match.group(1)
        
        # Board: pinterest.com/username/board-slug
        match = re.search(r"pinterest\.com/([^/]+)/([^/?]+)", url)
        if match:
            return f"{match.group(1)}/{match.group(2)}"
        
        # Short URL: pin.it/xxx
        match = re.search(r"pin\.it/([\w]+)", url)
        if match:
            return match.group(1)
        
        return None


# Register the scraper
registry.register(PinterestScraper)