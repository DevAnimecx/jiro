"""LinkedIn scraper using JSON-LD extraction (no auth, limited public data)."""

from __future__ import annotations

import html as _html
import json
import re
from typing import Any, Dict, Iterable, List, Optional

from jiro.scraping.social.base import BaseSocialScraper, SocialPost, SocialProfile, registry
from jiro.scraping.social.normalizer import build_post, build_profile, normalize_number
from jiro.log import get_logger

log = get_logger("jiro.scraping.social.linkedin")


class LinkedInScraper(BaseSocialScraper):
    """LinkedIn scraper using JSON-LD structured data extraction."""
    
    platform = "linkedin"
    url_patterns = [
        "linkedin.com",
    ]
    supported_actions = ["profile", "post", "company", "job", "search", "timeline"]
    rate_limit_rpm = 20
    requires_auth = False
    
    async def scrape_post(self, url: str) -> SocialPost:
        """Scrape a LinkedIn post (limited public access)."""
        # LinkedIn posts require authentication for full access
        # We'll extract what we can from JSON-LD
        html = await self._fetch_html(url)
        return self._extract_from_html(html, url)
    
    async def scrape_profile(self, username: str) -> SocialProfile:
        """Scrape a LinkedIn profile."""
        username = username.strip().rstrip("/")
        # Handle different URL formats
        if username.startswith("http"):
            profile_url = username
        elif username.startswith("/"):
            profile_url = f"https://linkedin.com{username}"
        elif "/" in username:
            # company/in/... form passed through the identifier field
            profile_url = f"https://linkedin.com/{username}"
        else:
            profile_url = f"https://linkedin.com/in/{username}"
        
        html = await self._fetch_html(profile_url, engine=f"{self.platform}:web")
        return self._extract_profile_from_html(html, profile_url)
    
    async def scrape_company(self, company_id: str) -> SocialProfile:
        """Scrape a LinkedIn company page."""
        company_id = company_id.strip().rstrip("/").lstrip("@")
        if company_id.startswith("http"):
            url = company_id
        elif company_id.startswith("/"):
            url = f"https://linkedin.com{company_id}"
        elif company_id.startswith("company/"):
            url = f"https://linkedin.com/{company_id}"
        else:
            url = f"https://linkedin.com/company/{company_id}"
        html = await self._fetch_html(url, engine=f"{self.platform}:web")
        return self._extract_company_from_html(html, url)
    
    async def search(self, query: str, limit: int = 25) -> List[SocialPost]:
        """Search LinkedIn (public web search fallback)."""
        # LinkedIn requires login for full search; Bing indexes public pages.
        try:
            results = await self._web_search_posts(query, limit, site="linkedin.com")
            if results:
                return results
        except Exception:
            log.debug("LinkedIn web search failed", exc_info=True)
        
        # Fallback: search LinkedIn's own search page (may redirect to login)
        try:
            search_url = f"https://www.linkedin.com/search/results/people/?keywords={query}"
            html = await self._fetch_html(search_url, engine=f"{self.platform}:web")
            results = self._parse_linkedin_search(html, limit)
            if results:
                return results
        except Exception:
            log.debug("silenced fallback", exc_info=True)
        
        return []

    def _parse_search_results(self, html: str, limit: int) -> List[SocialPost]:
        """Parse Google search results for LinkedIn content."""
        results = []
        from selectolax.lexbor import LexborHTMLParser as HTMLParser
        tree = HTMLParser(html)
        
        for item in tree.css("div.g")[:limit]:
            try:
                title_elem = item.css_first("h3")
                link_elem = item.css_first("a")
                snippet_elem = item.css_first("div.VwiC3b")
                
                if title_elem and link_elem:
                    title = title_elem.text(strip=True)
                    link = link_elem.attributes.get("href", "")
                    snippet = snippet_elem.text(strip=True) if snippet_elem else ""
                    
                    if "linkedin.com" in link and title:
                        results.append(build_post(
                            platform="linkedin",
                            post_type="search_result",
                            url=link,
                            id=link,
                            text=f"{title}\n{snippet}",
                            timestamp=None,
                            author={},
                            engagement={},
                            media=[],
                        ))
            except Exception:
                log.debug("silenced fallback", exc_info=True)
                continue
        
        return results

    def _parse_linkedin_search(self, html: str, limit: int) -> List[SocialPost]:
        """Parse LinkedIn search results page."""
        results = []
        
        # Try JSON-LD extraction
        json_ld_data = self._extract_json_ld(html)
        for data in json_ld_data:
            if isinstance(data, dict):
                if data.get("@type") in ["Person", "Organization"]:
                    results.append(build_post(
                        platform="linkedin",
                        post_type="search_result",
                        url=data.get("url", ""),
                        id=data.get("url", ""),
                        text=data.get("name", ""),
                        timestamp=None,
                        author={
                            "display_name": data.get("name", ""),
                            "username": data.get("identifier", ""),
                        },
                        engagement={},
                        media=[],
                    ))
        
        return results[:limit]
    
    def _extract_from_html(self, html: str, url: str) -> SocialPost:
        """Extract post data from HTML using JSON-LD."""
        post_data = None
        for data in self._iter_ld(html):
            types = data.get("@type", [])
            if isinstance(types, str):
                types = [types]
            if any(t in ["SocialMediaPosting", "Article", "BlogPosting"] for t in types):
                post_data = data
                break
        
        if not post_data:
            # Try to extract from meta tags
            post_data = self._extract_meta_tags(html)
        
        if not post_data:
            raise ValueError("Could not extract post data from LinkedIn page")
        
        return self._normalize_post(post_data, url)
    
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

    def _extract_profile_from_html(self, html: str, url: str) -> SocialProfile:
        """Extract profile data from HTML."""
        profile_data = None
        for data in self._iter_ld(html):
            types = data.get("@type", [])
            if isinstance(types, str):
                types = [types]
            if "Person" in types:
                profile_data = data
                break
        
        if not profile_data:
            profile_data = self._extract_meta_tags(html)
        
        if not profile_data:
            raise ValueError("Could not extract profile data from LinkedIn page")
        
        return self._normalize_profile(profile_data, url)
    
    def _extract_company_from_html(self, html: str, url: str) -> SocialProfile:
        """Extract company page data from HTML."""
        company_data = None
        for data in self._iter_ld(html):
            types = data.get("@type", [])
            if isinstance(types, str):
                types = [types]
            if any(t in types for t in ("Organization", "Corporation")):
                company_data = data
                break
        
        if not company_data:
            company_data = self._extract_meta_tags(html)
        
        if not company_data:
            raise ValueError("Could not extract company data from LinkedIn page")
        
        return self._normalize_company(company_data, url)
    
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
        """Extract Open Graph and other meta tags (any attribute order)."""
        data: Dict[str, Any] = {}
        for tag in re.findall(r"<meta\b[^>]*>", html, re.IGNORECASE):
            attrs: Dict[str, str] = {}
            for m in re.finditer(r'([\w:-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', tag):
                attrs[m.group(1).lower()] = _html.unescape(m.group(2) or m.group(3) or "")
            key = attrs.get("property") or attrs.get("name")
            content = attrs.get("content", "")
            if key and content:
                data.setdefault(key.lower(), content)
                if key.lower().startswith("og:"):
                    data.setdefault(key.lower()[3:], content)
        return data
    
    @staticmethod
    def _image_url(value: Any) -> str:
        """Pull a URL out of JSON-LD image/logo shapes."""
        if isinstance(value, str):
            return value
        if isinstance(value, dict):
            return value.get("url", "") or value.get("contentUrl", "") or ""
        if isinstance(value, list) and value:
            return LinkedInScraper._image_url(value[0])
        return ""

    @staticmethod
    def _clean_username(url: str, kind: str = "in") -> str:
        match = re.search(rf"/{kind}/([^/?#]+)", url)
        if match:
            return match.group(1)
        match = re.search(r"linkedin\.com/([^/?#]+)", url)
        return match.group(1) if match else url.rstrip("/").split("/")[-1]
    
    def _normalize_post(self, data: Dict[str, Any], url: str) -> SocialPost:
        """Normalize LinkedIn post."""
        author_obj = data.get("author")
        author = {
            "username": author_obj.get("name", "") if isinstance(author_obj, dict) else str(author_obj or ""),
            "display_name": author_obj.get("name", "") if isinstance(author_obj, dict) else str(author_obj or ""),
            "avatar": self._image_url(author_obj.get("image")) if isinstance(author_obj, dict) else "",
        }
        
        interaction = data.get("interactionStatistic")
        if isinstance(interaction, list) and interaction:
            interaction = interaction[0]
        engagement = {
            "likes": normalize_number(interaction.get("userInteractionCount")) if isinstance(interaction, dict) else None,
            "comments": None,
            "shares": None,
        }
        
        media = []
        if data.get("image"):
            images = data["image"] if isinstance(data["image"], list) else [data["image"]]
            for img in images:
                img_url = img if isinstance(img, str) else img.get("url", "") or img.get("contentUrl", "")
                if img_url:
                    media.append({"type": "image", "url": img_url})
        
        return build_post(
            platform="linkedin",
            post_type="post",
            url=url,
            id=data.get("@id", "") or url.rstrip("/").split("/")[-1],
            text=data.get("text", "") or data.get("description", "") or data.get("og:description", ""),
            timestamp=data.get("datePublished") or data.get("dateCreated"),
            author=author,
            engagement=engagement,
            media=media,
        )
    
    def _normalize_profile(self, data: Dict[str, Any], url: str) -> SocialProfile:
        """Normalize LinkedIn profile."""
        username = self._clean_username(url, "in")
        
        author = {
            "username": username,
            "display_name": data.get("name", "") or data.get("og:title", "").replace(" | LinkedIn", ""),
            "avatar": self._image_url(data.get("image")) or data.get("og:image", ""),
            "verified": False,
            "followers": None,
            "bio": data.get("description", "") or data.get("og:description", ""),
            "location": data.get("location", {}).get("name", "") if isinstance(data.get("location"), dict) else data.get("location", ""),
        }
        
        # Extract headline/position
        headline = data.get("jobTitle", "") or data.get("description", "")
        
        return build_profile(
            platform="linkedin",
            username=username,
            url=url,
            profile_data={"author": author, "engagement": {"headline": headline}, "id": data.get("@id", "")},
        )
    
    def _normalize_company(self, data: Dict[str, Any], url: str) -> SocialProfile:
        """Normalize LinkedIn company page."""
        company_name = data.get("name", "") or data.get("og:title", "").replace(" | LinkedIn", "")
        username = self._clean_username(url, "company")
        
        location = ""
        loc = data.get("location")
        if isinstance(loc, dict):
            address = loc.get("address")
            location = address.get("addressLocality", "") if isinstance(address, dict) else loc.get("name", "")
        
        author = {
            "username": username,
            "display_name": company_name or username,
            "avatar": self._image_url(data.get("logo")) or self._image_url(data.get("image")) or data.get("og:image", ""),
            "verified": True,
            "followers": None,
            "bio": data.get("description", "") or data.get("og:description", ""),
            "location": location,
        }
        
        return build_profile(
            platform="linkedin",
            username=username,
            url=url,
            profile_data={"author": author, "engagement": {}, "id": data.get("@id", ""), "type": "company"},
        )
    
    async def scrape_timeline(self, username: str, limit: int = 20) -> List[SocialPost]:
        """Get recent activity from a LinkedIn profile."""
        username = username.strip().rstrip("/")
        profile_url = username if username.startswith("http") else f"https://linkedin.com/in/{username}"
        try:
            html = await self._fetch_html(profile_url, engine=f"{self.platform}:web")
            results = self._parse_timeline(html, profile_url, limit)
            if results:
                return results
        except Exception as exc:
            log.debug("LinkedIn timeline HTML failed: %s", exc)
        return await self._web_search_posts(
            username, limit, site="linkedin.com", url_must_contain="/posts/"
        )

    def _parse_timeline(self, html: str, base_url: str, limit: int) -> List[SocialPost]:
        """Parse timeline posts from LinkedIn profile HTML."""
        results = []
        
        # Look for activity/feed posts in the HTML
        from selectolax.lexbor import LexborHTMLParser as HTMLParser
        tree = HTMLParser(html)
        
        for item in tree.css("div.feed-shared-update-v2, div.occludable-update, article")[:limit]:
            try:
                # Extract post content
                text_elem = item.css_first(".feed-shared-text, .update-text")
                text = text_elem.text(strip=True) if text_elem else ""
                
                # Extract link
                link_elem = item.css_first("a[href*='/activity/'], a[href*='/posts/']")
                link = link_elem.attributes.get("href", "") if link_elem else base_url
                if link and not link.startswith("http"):
                    link = f"https://linkedin.com{link}"
                
                # Extract timestamp
                time_elem = item.css_first("time, .feed-shared-relative-date")
                timestamp = time_elem.attributes.get("datetime", "") if time_elem else None
                
                if text:
                    results.append(build_post(
                        platform="linkedin",
                        post_type="post",
                        url=link,
                        id=link.split("/")[-1],
                        text=text[:500],
                        timestamp=timestamp,
                        author={},
                        engagement={},
                        media=[],
                    ))
            except Exception:
                log.debug("silenced fallback", exc_info=True)
                continue
        
        # Fallback: use JSON-LD
        if not results:
            json_ld_data = self._extract_json_ld(html)
            for data in json_ld_data:
                if isinstance(data, dict) and data.get("@type") in ["SocialMediaPosting", "Article"]:
                    results.append(self._normalize_post(data, data.get("url", base_url)))
        
        return results[:limit]
    
    def extract_identifier(self, url: str) -> Optional[str]:
        """Extract username or post ID from LinkedIn URL."""
        # Profile: linkedin.com/in/username
        match = re.search(r"linkedin\.com/in/([^/?]+)", url)
        if match:
            return match.group(1)
        
        # Company: linkedin.com/company/name
        match = re.search(r"linkedin\.com/company/([^/?]+)", url)
        if match:
            return match.group(1)
        
        # Post: linkedin.com/feed/update/urn:li:activity:id
        match = re.search(r"feed/update/([^/?]+)", url)
        if match:
            return match.group(1)
        
        # Post: linkedin.com/posts/slug
        match = re.search(r"linkedin\.com/posts/([^/?]+)", url)
        if match:
            return match.group(1)
        
        return None


# Register the scraper
registry.register(LinkedInScraper)