"""Telegram scraper using web preview (t.me/s/ channel preview)."""

from __future__ import annotations

import re
from typing import List, Optional

from jiro.scraping.social.base import BaseSocialScraper, SocialPost, SocialProfile, registry
from jiro.scraping.social.normalizer import build_post, build_profile, normalize_number
from jiro.log import get_logger

log = get_logger("jiro.scraping.social.telegram")


class TelegramScraper(BaseSocialScraper):
    """Telegram scraper using web preview (t.me/s/channel for public channels)."""
    
    platform = "telegram"
    url_patterns = [
        "t.me",
        "telegram.me",
        "telegram.org",
    ]
    supported_actions = ["channel", "post", "message", "search", "timeline"]
    rate_limit_rpm = 100
    requires_auth = False
    
    PREVIEW_URL = "https://t.me/s/"
    
    async def scrape_post(self, url: str) -> SocialPost:
        """Scrape a Telegram message."""
        # URL formats:
        # https://t.me/channel/123 (message in channel)
        # https://t.me/c/123456789/123 (message in private channel - won't work)
        
        match = re.search(r"t\.me/([^/]+)/(\d+)", url)
        if not match:
            raise ValueError("Invalid Telegram message URL format")
        
        channel = match.group(1)
        message_id = match.group(2)
        
        return await self._get_message(channel, message_id, url)
    
    async def scrape_profile(self, username: str) -> SocialProfile:
        """Scrape a Telegram channel/profile."""
        # Remove @ if present
        username = username.lstrip("@")
        
        # Handle different formats
        if username.startswith("c/"):
            # Private channel - can't scrape
            raise ValueError("Private channels cannot be scraped")
        
        return await self._get_channel(username)
    
    async def get_channel_messages(self, channel: str, limit: int = 50) -> List[SocialPost]:
        """Get messages from a public channel."""
        url = f"{self.PREVIEW_URL}{channel}"
        html = await self._fetch_html(url)
        
        return self._parse_channel_page(html, channel, limit)
    
    async def search(self, query: str, limit: int = 25) -> List[SocialPost]:
        """Search Telegram public channels/groups via Lyzem (Bing fallback)."""
        results = await self._search_lyzem(query, limit)
        if results:
            return results[:limit]

        from urllib.parse import quote_plus

        search_url = f"https://www.bing.com/search?q={quote_plus('site:t.me ' + query)}"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        }
        
        try:
            text, resp = await self.client.get(search_url, engine=f"{self.platform}:bing", extra_headers=headers)
            return self._parse_search_results(text, limit)
        except Exception as exc:
            log.debug("Telegram search failed: %s", exc)
            return []

    async def _search_lyzem(self, query: str, limit: int) -> List[SocialPost]:
        """Search public Telegram channels/groups/bots through Lyzem."""
        from selectolax.lexbor import LexborHTMLParser as HTMLParser

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        }
        results: List[SocialPost] = []
        seen = set()
        for kind in ("channels", "groups", "bots"):
            if len(results) >= limit:
                break
            try:
                text, resp = await self.client.get("https://lyzem.com/search", engine=f"{self.platform}:lyzem",
                    params={"q": query, "f": kind},
                    extra_headers=headers,
                )
            except Exception as exc:
                log.debug("Lyzem %s search failed: %s", kind, exc)
                continue
            if getattr(resp, "status_code", 200) != 200:
                continue
            tree = HTMLParser(text)
            for item in tree.css("li.search-result, .search-result"):
                title_link = item.css_first(".search-result-title a") or item.css_first("a[href*='t.me/']")
                if not title_link:
                    continue
                link = title_link.attributes.get("href", "")
                m = re.search(r"t\.me/([A-Za-z0-9_]+)", link)
                if not m:
                    continue
                channel = m.group(1)
                key = channel.lower()
                if key in seen:
                    continue
                seen.add(key)
                title = title_link.text(strip=True)
                desc_elem = item.css_first(".search-result-descr")
                desc = desc_elem.text(strip=True) if desc_elem else ""
                body = "\n".join(part for part in (title, desc) if part).strip() or title or channel
                results.append(
                    build_post(
                        platform="telegram",
                        post_type="search_result",
                        url=f"https://t.me/{channel}",
                        id=channel,
                        text=body,
                        timestamp=None,
                        author={"username": channel, "display_name": title or channel},
                        engagement={},
                        media=[],
                    )
                )
                if len(results) >= limit:
                    break
        return results

    def _parse_search_results(self, html: str, limit: int) -> List[SocialPost]:
        """Parse Bing search results for Telegram content."""
        results = []
        from selectolax.lexbor import LexborHTMLParser as HTMLParser
        from jiro.scraping.client import normalize_url
        tree = HTMLParser(html)
        
        for item in tree.css("li.b_algo")[: limit * 2]:
            try:
                link_elem = item.css_first("h2 a") or item.css_first("a")
                if not link_elem:
                    continue
                title = link_elem.text(strip=True)
                link = normalize_url(link_elem.attributes.get("href", ""))
                snippet_elem = item.css_first("p") or item.css_first("div.b_caption")
                snippet = snippet_elem.text(strip=True) if snippet_elem else ""
                
                if "t.me/" not in link:
                    continue
                
                channel = re.search(r"t\.me/([^/?#]+)", link)
                channel_name = channel.group(1) if channel else ""
                msg = re.search(r"t\.me/[^/]+/(\d+)", link)
                
                results.append(build_post(
                    platform="telegram",
                    post_type="search_result",
                    url=link,
                    id=msg.group(1) if msg else channel_name,
                    text=f"{title}\n{snippet}".strip(),
                    timestamp=None,
                    author={"username": channel_name, "display_name": title},
                    engagement={},
                    media=[],
                ))
                if len(results) >= limit:
                    break
            except Exception:
                log.debug("silenced fallback", exc_info=True)
                continue
        
        return results
    
    async def _get_message(self, channel: str, message_id: str, url: str) -> SocialPost:
        """Get a single message from the embed or channel preview."""
        candidates = [
            f"https://t.me/{channel}/{message_id}?embed=1",
            f"{self.PREVIEW_URL}{channel}/{message_id}",
        ]
        for page_url in candidates:
            try:
                html = await self._fetch_html(page_url)
            except Exception as exc:
                log.debug("Telegram message fetch failed for %s: %s", page_url, exc)
                continue
            
            for msg in self._parse_channel_page(html, channel, 50):
                if str(msg.get("data", {}).get("id", "")) == str(message_id):
                    return msg
            
            single = self._parse_single_message(html, channel, message_id, url)
            if single:
                return single
        
        raise ValueError("Message not found in channel preview")

    def _parse_single_message(
        self, html: str, channel: str, message_id: str, url: str
    ) -> Optional[SocialPost]:
        """Fallback for embed pages without a data-post attribute."""
        from selectolax.lexbor import LexborHTMLParser as HTMLParser

        tree = HTMLParser(html)
        text_elem = tree.css_first("div.tgme_widget_message_text")
        text = text_elem.text(strip=True) if text_elem else ""

        if not text:
            meta = re.search(
                r'<meta[^>]+(?:property|name)=["\'](?:og:description|description)["\'][^>]+content=["\']([^"\']*)',
                html,
                re.IGNORECASE,
            )
            if not meta:
                meta = re.search(
                    r'<meta[^>]+content=["\']([^"\']*)["\'][^>]+(?:property|name)=["\'](?:og:description|description)["\']',
                    html,
                    re.IGNORECASE,
                )
            text = meta.group(1) if meta else ""

        if not text:
            return None

        media = []
        for img_elem in tree.css("a.tgme_widget_message_photo_wrap"):
            href = img_elem.attributes.get("href", "")
            if href:
                media.append({"type": "image", "url": href})

        return build_post(
            platform="telegram",
            post_type="message",
            url=url or f"https://t.me/{channel}/{message_id}",
            id=message_id,
            text=text,
            timestamp=None,
            author={"username": channel, "display_name": self._extract_channel_name(html) or channel},
            engagement={},
            media=media,
        )
    
    async def _get_channel(self, username: str) -> SocialProfile:
        """Get channel info from preview page."""
        url = f"{self.PREVIEW_URL}{username}"
        html = await self._fetch_html(url)
        
        return self._parse_channel_info(html, username, url)
    
    async def scrape_timeline(self, username: str, limit: int = 20) -> List[SocialPost]:
        """Get messages from a public channel (alias for get_channel_messages)."""
        return await self.get_channel_messages(username, limit)
    
    def _parse_channel_page(self, html: str, channel: str, limit: int) -> List[SocialPost]:
        """Parse channel preview page for messages using selectolax."""
        from selectolax.lexbor import LexborHTMLParser as HTMLParser
        tree = HTMLParser(html)
        messages = []
        
        for msg_elem in tree.css("div.tgme_widget_message")[:limit]:
            try:
                # Extract post ID from data-post attribute
                post_data = msg_elem.attributes.get("data-post", "")
                parts = post_data.split("/")
                if len(parts) != 2:
                    continue
                message_id = parts[1]
                
                # Extract text
                text_elem = msg_elem.css_first("div.tgme_widget_message_text")
                text = text_elem.text(strip=True) if text_elem else ""
                
                # Extract timestamp
                time_elem = msg_elem.css_first("time")
                timestamp = time_elem.attributes.get("datetime") if time_elem else None
                
                # Extract media
                media = []
                for img_elem in msg_elem.css("a.tgme_widget_message_photo_wrap"):
                    href = img_elem.attributes.get("href", "")
                    if href:
                        media.append({"type": "image", "url": href})
                for video_elem in msg_elem.css("video"):
                    src = video_elem.attributes.get("src", "")
                    if src:
                        media.append({"type": "video", "url": src})
                
                # Extract views/forwards
                views_elem = msg_elem.css_first("span.tgme_widget_message_views")
                views = views_elem.text(strip=True) if views_elem else None
                
                forwards_elem = msg_elem.css_first("span.tgme_widget_message_forwards")
                forwards = forwards_elem.text(strip=True) if forwards_elem else None
                
                # Channel name
                channel_name = self._extract_channel_name(html)
                
                messages.append(build_post(
                    platform="telegram",
                    post_type="message",
                    url=f"https://t.me/{channel}/{message_id}",
                    id=message_id,
                    text=text,
                    timestamp=timestamp,
                    author={
                        "username": channel,
                        "display_name": channel_name or channel,
                    },
                    engagement={
                        "views": normalize_number(views),
                        "shares": normalize_number(forwards),
                    },
                    media=media,
                ))
            except Exception as e:
                log.debug("Failed to parse message widget: %s", e)
                continue
        
        return messages
    
    def _parse_channel_info(self, html: str, username: str, url: str) -> SocialProfile:
        """Parse channel info from preview page using selectolax."""
        from selectolax.lexbor import LexborHTMLParser as HTMLParser
        tree = HTMLParser(html)
        
        # Channel title
        title_elem = tree.css_first("div.tgme_page_title")
        title = title_elem.text(strip=True) if title_elem else username
        
        # Channel description
        desc_elem = tree.css_first("div.tgme_page_description")
        description = desc_elem.text(strip=True) if desc_elem else ""
        
        # Channel photo
        photo = ""
        photo_elem = tree.css_first("div.tgme_page_photo img, div.tgme_page_photo")
        if photo_elem:
            photo = photo_elem.attributes.get("src", "") or photo_elem.attributes.get("style", "")
            if "url(" in photo:
                photo = re.search(r"url\(['\"]?([^'\")]+)['\"]?\)", photo)
                photo = photo.group(1) if photo else ""
        
        # Subscriber count
        members = ""
        extra_elem = tree.css_first("div.tgme_page_extra")
        members = extra_elem.text(strip=True) if extra_elem else ""
        
        # Verified badge
        verified = bool(tree.css_first("div.tgme_page_verified, .tgme_page_verified"))
        
        return build_profile(
            platform="telegram",
            username=username,
            url=url,
            profile_data={"author": {
                "username": username,
                "display_name": title,
                "avatar": photo,
                "verified": verified,
                "followers": normalize_number(members),
                "bio": description,
            }, "engagement": {}, "id": username},
        )
    
    def _extract_channel_name(self, html: str) -> str:
        """Extract channel name from page using selectolax."""
        try:
            from selectolax.lexbor import LexborHTMLParser as HTMLParser
            tree = HTMLParser(html)
            title_elem = tree.css_first("div.tgme_page_title")
            if title_elem:
                return title_elem.text(strip=True)
        except Exception:
            log.debug("silenced fallback", exc_info=True)
        return ""
    
    def extract_identifier(self, url: str) -> Optional[str]:
        """Extract channel or message identifier."""
        # Message: t.me/channel/123
        match = re.search(r"t\.me/([^/]+)/(\d+)", url)
        if match:
            return f"{match.group(1)}/{match.group(2)}"
        
        # Channel: t.me/channel
        match = re.search(r"t\.me/([^/?]+)", url)
        if match:
            return match.group(1)
        
        return None


# Register the scraper
registry.register(TelegramScraper)