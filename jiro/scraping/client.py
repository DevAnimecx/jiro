"""HTTP client for direct scraping.

* ``curl_cffi`` with browser TLS impersonation (Chrome/Firefox/Safari fingerprints).
* ``httpx`` fallback when ``curl_cffi`` is unavailable.
* Rotating user agents, browser-ish headers, and geographic header spoofing.
* Per-engine cookie jar persistence for session continuity.
* Referer chain simulation for natural browsing patterns.
* Retries with exponential backoff + jitter.
* BYOK proxy support (single URL or rotating list).
* Blocked-response detection (CAPTCHA / anomaly / 403/429) → ``EngineBlockedError``
  so the fallback chain can kick in.
* Per-engine circuit breaker to fail fast on repeatedly-blocked engines.
"""

from __future__ import annotations

import asyncio
import json as _json
import random
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from jiro.browser import BrowserFetcher, playwright_available
from jiro.proxy import ProxyManager

try:
    from curl_cffi.requests import AsyncSession as CurlAsyncSession

    _CURL_CFFI_AVAILABLE = True
except ImportError:
    _CURL_CFFI_AVAILABLE = False

try:
    import httpx
except ImportError:
    httpx = None  # type: ignore[assignment]

try:  # HTTP/2 support (optional dependency: pip install httpx[http2])
    import h2  # noqa: F401

    _HTTP2_AVAILABLE = True
except ImportError:
    _HTTP2_AVAILABLE = False

from jiro.config import Settings
from jiro.errors import (
    EngineBlockedError,
    EngineError,
    EngineTimeoutError,
    ScrapeError,
    SSRFError,
)
from jiro.security import async_validate_target_url
from jiro.log import get_logger as _get_logger

_ssrf_log = _get_logger("jiro.security")
_cookies_log = _get_logger("jiro.cookies")

def _sanitize_url_for_error(url: str) -> str:
    """Strip potentially sensitive query parameters from URL for error messages."""
    try:
        parsed = urllib.parse.urlparse(url)
        if parsed.query:
            return urllib.parse.urlunparse((
                parsed.scheme, parsed.netloc, parsed.path,
                parsed.params, "[redacted]", parsed.fragment,
            ))
        return url
    except Exception:
        return "[invalid url]"

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)"
    " Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)"
    " Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko)"
    " Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko)"
    " Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:126.0) Gecko/20100101 Firefox/126.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:125.0) Gecko/20100101 Firefox/125.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko)"
    " Version/17.4 Safari/605.1.15",
]

# Substrings that indicate a bot-wall page, per engine.
BLOCK_MARKERS: Dict[str, Tuple[str, ...]] = {
    "google": ("enablejs", "unusual traffic", "sorry/index", "captcha", "recaptcha",
               "detected unusual traffic", "consent.google", "before you continue"),
    "bing": ("captcha", "si_captcha", "unusual amount of traffic",
             "<title>challenge", "id=\"challengeform\"", "verify you are human",
             "access denied", "rate limit exceeded"),
    "duckduckgo": ("anomaly", "captcha", "challenge", "bot detection"),
    "brave": ("captcha", "blocked", "unusual", "verify you are human"),
    "youtube": ("captcha", "blocked", "unusual", "sign in",
                "before you continue", "verify you are human"),
    "amazon": ("captcha", "robot", "automated", "unusual traffic",
               "enter the characters", "blocked"),
    "ebay": ("captcha", "blocked", "unusual", "verify you are human",
             "access denied", "robot"),
    "yandex": ("captcha", "blocked", "unusual", "robot",
               "check if you are not a robot"),
    "baidu": ("captcha", "blocked", "unusual", "verify you are human",
              "verify you are human"),
}

# Adaptive delay ranges per engine (min_seconds, max_seconds) — avoid detection.
_ADAPTIVE_DELAYS: Dict[str, Tuple[float, float]] = {
    "google": (1.5, 3.5),
    "bing": (0.5, 1.5),
    "duckduckgo": (0.3, 1.0),
    "brave": (0.5, 1.5),
    "youtube": (1.0, 2.5),
    "amazon": (2.0, 4.0),
    "ebay": (1.5, 3.0),
    "yandex": (1.0, 2.5),
    "baidu": (1.0, 2.5),
}

HEADER_TEMPLATE = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,"
              "*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Sec-Ch-Ua": '"Chromium";v="125", "Not.A/Brand";v="24", "Google Chrome";v="125"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"Windows"',
    "Cache-Control": "max-age=0",
}

# Per-engine extra headers to look more like a real browser.
ENGINE_HEADERS: Dict[str, Dict[str, str]] = {
    "bing": {
        "Referer": "https://www.bing.com/",
        "Sec-Fetch-Site": "same-origin",
    },
    "google": {
        "Referer": "https://www.google.com/",
        "Sec-Fetch-Site": "same-origin",
    },
    "duckduckgo": {
        "Referer": "https://duckduckgo.com/",
        "Sec-Fetch-Site": "same-origin",
    },
    "brave": {
        "Referer": "https://search.brave.com/",
        "Sec-Fetch-Site": "same-origin",
    },
}

# curl_cffi browser impersonation profiles — rotate these for TLS fingerprint diversity.
_BROWSER_PROFILES: List[str] = [
    "chrome131",
    "chrome124",
    "chrome120",
    "chrome116",
    "chrome110",
    "chrome107",
    "chrome104",
    "chrome101",
    "chrome100",
    "chrome99",
    "firefox147",
    "firefox144",
    "firefox135",
    "firefox133",
    "safari18_0",
    "safari17_0",
    "safari15_5",
    "safari15_3",
    "edge101",
    "edge99",
]

# Geographic header variations for different regions.
_GEO_HEADERS: List[Dict[str, str]] = [
    {"Accept-Language": "en-US,en;q=0.9", "Sec-Ch-Ua-Platform": '"Windows"'},
    {"Accept-Language": "en-GB,en;q=0.9", "Sec-Ch-Ua-Platform": '"Windows"'},
    {"Accept-Language": "en-US,en;q=0.9", "Sec-Ch-Ua-Platform": '"macOS"'},
    {"Accept-Language": "en-CA,en;q=0.9", "Sec-Ch-Ua-Platform": '"Windows"'},
    {"Accept-Language": "en-AU,en;q=0.9", "Sec-Ch-Ua-Platform": '"macOS"'},
    {"Accept-Language": "en-US,en;q=0.9,es;q=0.8", "Sec-Ch-Ua-Platform": '"Windows"'},
]

# Per-engine referer chains (simulate natural navigation to the search engine).
_REFERER_CHAINS: Dict[str, List[str]] = {
    "bing": [
        "https://www.bing.com/",
        "https://www.bing.com/search?q=",
    ],
    "google": [
        "https://www.google.com/",
        "https://www.google.com/search?q=",
    ],
    "duckduckgo": [
        "https://duckduckgo.com/",
        "https://duckduckgo.com/?q=",
    ],
    "brave": [
        "https://search.brave.com/",
        "https://search.brave.com/search?q=",
    ],
}


class CircuitBreaker:
    """Fail fast after N consecutive failures, then cool down."""

    def __init__(self, threshold: int = 3, cooldown: float = 60.0) -> None:
        self.threshold = threshold
        self.cooldown = cooldown
        self._failures: Dict[str, int] = {}
        self._open_until: Dict[str, float] = {}

    def is_open(self, engine: str) -> bool:
        if self._open_until.get(engine, 0) > time.time():
            return True
        return False

    def record_success(self, engine: str) -> None:
        self._failures.pop(engine, None)
        self._open_until.pop(engine, None)

    def record_failure(self, engine: str) -> None:
        self._failures[engine] = self._failures.get(engine, 0) + 1
        if self._failures[engine] >= self.threshold:
            self._open_until[engine] = time.time() + self.cooldown
            self._failures[engine] = 0


class EngineRateLimiter:
    """Per-engine rate limiting with token bucket + burst allowance."""

    def __init__(self, limits: Dict[str, Dict[str, int]]) -> None:
        self.limits = limits
        self._buckets: Dict[str, Dict[str, Any]] = {}

    def _get_bucket(self, engine: str) -> Dict[str, Any]:
        if engine not in self._buckets:
            limit = self.limits.get(engine, {"rpm": 60, "burst": 10})
            self._buckets[engine] = {
                "tokens": float(limit["burst"]),
                "max_tokens": float(limit["burst"]),
                "refill_rate": limit["rpm"] / 60.0,  # tokens per second
                "last_refill": time.time(),
            }
        return self._buckets[engine]

    def _refill(self, bucket: Dict[str, Any]) -> None:
        now = time.time()
        elapsed = now - bucket["last_refill"]
        bucket["tokens"] = min(bucket["max_tokens"], bucket["tokens"] + elapsed * bucket["refill_rate"])
        bucket["last_refill"] = now

    async def acquire(self, engine: str, tokens: int = 1) -> float:
        """Acquire tokens, returning wait time in seconds."""
        bucket = self._get_bucket(engine)
        self._refill(bucket)

        if bucket["tokens"] >= tokens:
            bucket["tokens"] -= tokens
            return 0.0

        # Calculate wait time
        needed = tokens - bucket["tokens"]
        wait_time = needed / bucket["refill_rate"]
        await asyncio.sleep(wait_time)

        # Refill after wait
        self._refill(bucket)
        bucket["tokens"] -= tokens
        return wait_time

    def try_acquire(self, engine: str, tokens: int = 1) -> bool:
        """Try to acquire tokens without blocking. Returns True if successful."""
        bucket = self._get_bucket(engine)
        self._refill(bucket)

        if bucket["tokens"] >= tokens:
            bucket["tokens"] -= tokens
            return True
        return False

    def get_available(self, engine: str) -> float:
        """Get available tokens for an engine."""
        bucket = self._get_bucket(engine)
        self._refill(bucket)
        return bucket["tokens"]

    def reset(self, engine: Optional[str] = None) -> None:
        """Reset rate limiter for an engine or all engines."""
        if engine:
            self._buckets.pop(engine, None)
        else:
            self._buckets.clear()


class BrowserFingerprint:
    """Rotates browser profiles, geographic headers, and viewport sizes."""

    def __init__(self) -> None:
        self._profile_idx = 0
        self._geo_idx = 0

    def next_profile(self) -> str:
        profile = _BROWSER_PROFILES[self._profile_idx % len(_BROWSER_PROFILES)]
        self._profile_idx += 1
        return profile

    def next_geo_headers(self) -> Dict[str, str]:
        geo = _GEO_HEADERS[self._geo_idx % len(_GEO_HEADERS)]
        self._geo_idx += 1
        return dict(geo)


class EngineCookieJar:
    """Per-engine cookie jar for session persistence (memory + optional SQLite)."""

    def __init__(self, db: Optional[Any] = None) -> None:
        self._cookies: Dict[str, Dict[str, str]] = {}
        self._db = db

    async def load(self) -> None:
        """Load persisted cookies from SQLite."""
        if self._db is not None:
            try:
                loaded = await self._db.cookie_load_all()
                self._cookies.update(loaded)
            except Exception as exc:  # signal but never crash the client
                _cookies_log.warning("cookie load failed",
                                     extra={"engine": "*", "error": str(exc)})

    async def save(self, engine: str) -> None:
        """Persist current engine cookies to SQLite."""
        if self._db is not None and engine in self._cookies:
            try:
                await self._db.cookie_save(engine, self._cookies[engine])
            except Exception as exc:  # signal but never crash the client
                _cookies_log.warning("cookie save failed",
                                     extra={"engine": engine, "error": str(exc)})

    def update(self, engine: str, set_cookie_headers: List[str]) -> None:
        """Parse Set-Cookie headers and store cookies per engine."""
        if engine not in self._cookies:
            self._cookies[engine] = {}
        for header in set_cookie_headers:
            parts = header.split(";", 1)[0].strip()
            if "=" in parts:
                k, v = parts.split("=", 1)
                self._cookies[engine][k.strip()] = v.strip()

    def get_dict(self, engine: str) -> Dict[str, str]:
        return dict(self._cookies.get(engine, {}))

    def clear(self, engine: Optional[str] = None) -> None:
        if engine:
            self._cookies.pop(engine, None)
        else:
            self._cookies.clear()


class ScrapingClient:
    def __init__(self, settings: Settings, db: Optional[Any] = None, *,
                 allow_private_targets: bool = False) -> None:
        self.settings = settings
        self.timeout = settings.timeout
        self.retries = settings.retries
        self.breaker = CircuitBreaker()
        self.rate_limiter = EngineRateLimiter(settings.rate_limits_per_engine)
        self.proxies = ProxyManager(settings)
        self.fingerprint = BrowserFingerprint()
        self.cookie_jar = EngineCookieJar(db)
        self.browser_fallback = BrowserFetcher() if (
            settings.get("scraping.browser_fallback", False)
            and playwright_available()
        ) else None
        self._curl_sessions: Dict[str, Any] = {}  # per-engine curl_cffi sessions
        self._client: Any = None  # httpx fallback
        # Pooled httpx clients, keyed by proxy URL, so proxied requests reuse
        # connections instead of handshaking per request.
        self._proxy_clients: Dict[str, Any] = {}
        self._proxy_clients_lock: asyncio.Lock = asyncio.Lock()
        self._db = db  # for proxy cost tracking
        self._proxy_costs: Dict[str, List[float]] = {}  # per-proxy latencies
        # SSRF guard: refuse to scrape the server's own host.
        host = settings.host
        own_hosts = []
        if host and host not in ("0.0.0.0", "::", "*"):
            own_hosts.append(host)
        own_hosts.append("localhost")
        self._own_hosts = own_hosts
        # Permit private/loopback scrape targets. Off by default and never
        # enabled from user input: it exists so an integration test can point
        # the client at a controlled local fixture server.
        self._allow_private_targets = bool(allow_private_targets)
        # robots.txt enforcement for user-supplied scrape targets.
        robots_cfg = settings.robots_txt
        self._respect_robots = bool(robots_cfg.get("enabled", True))
        self._robots_strict = bool(robots_cfg.get("strict_mode", False))
        self._robots_cache: Dict[str, tuple] = {}
        self._robots_cache_ttl = float(robots_cfg.get("cache_ttl_seconds", 3600))

    def _next_proxy(self) -> Optional[str]:
        return self.proxies.next()

    async def init(self) -> None:
        """Initialize the client (load persisted cookies)."""
        await self.cookie_jar.load()

    async def _get_curl_session(self, engine: str, impersonate: Optional[str] = None) -> Any:
        """Get or create a curl_cffi AsyncSession with browser impersonation.

        Uses the stealth engine for TLS/JA3 fingerprint rotation, cycling
        through Chrome/Firefox/Safari profiles per request to avoid detection.
        Some hosts reject a specific TLS fingerprint (Yahoo answers Chrome
        impersonation with HTTP 500), so callers can pin a profile.
        """
        key = f"{engine}#{impersonate}" if impersonate else engine
        if key not in self._curl_sessions:
            from jiro.stealth import get_impersonation_profile
            profile = impersonate or get_impersonation_profile()
            session: Any = CurlAsyncSession(
                impersonate=profile,  # type: ignore[arg-type]
                timeout=self.timeout,
            )
            self._curl_sessions[key] = session
        return self._curl_sessions[key]

    async def client(self) -> Any:
        """Get httpx client (fallback when curl_cffi unavailable)."""
        if self._client is None or (hasattr(self._client, 'is_closed') and self._client.is_closed):
            limits = httpx.Limits(max_connections=100, max_keepalive_connections=20)
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout, connect=10.0),
                limits=limits,
                follow_redirects=True,
                headers={"User-Agent": random.choice(USER_AGENTS)},
                http2=_HTTP2_AVAILABLE,
                trust_env=False,
            )
        return self._client

    async def close(self) -> None:
        # Persist cookies before closing
        for engine in list(self.cookie_jar._cookies.keys()):
            await self.cookie_jar.save(engine)
        for session in self._curl_sessions.values():
            try:
                await session.close()
            except Exception:
                pass
        self._curl_sessions.clear()
        for proxy_client in list(self._proxy_clients.values()):
            try:
                if not getattr(proxy_client, "is_closed", False):
                    await proxy_client.aclose()
            except Exception:
                pass
        self._proxy_clients.clear()
        if self._client is not None:
            try:
                if hasattr(self._client, 'is_closed') and not self._client.is_closed:
                    await self._client.aclose()
            except Exception:
                pass
            self._client = None
        if self.browser_fallback is not None:
            await self.browser_fallback.close()

    async def _headers(self, engine: str, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        from jiro.stealth import build_stealth_headers

        # Use stealth engine for realistic browser headers with fingerprint rotation
        headers = build_stealth_headers(engine)

        # Rotate user agent if configured
        if self.settings.user_agent_rotation:
            if "User-Agent" not in headers:
                headers["User-Agent"] = random.choice(USER_AGENTS)

        # Add engine-specific headers
        headers.update(ENGINE_HEADERS.get(engine, {}))
        headers.update(extra or {})

        # Add cookies from jar
        cookies = self.cookie_jar.get_dict(engine)
        if cookies:
            cookie_str = "; ".join(f"{k}={v}" for k, v in cookies.items())
            headers["Cookie"] = cookie_str

        # Simulate human-like delay before request (anti-detection)
        if self.settings.get("scraping.stealth.delay_between_requests", True):
            if random.random() < 0.1:  # 10% of requests get a small delay
                import asyncio as _asyncio
                await _asyncio.sleep(0.1 + random.random() * 0.2)

        return headers

    async def _validate_response_url(self, url: str, response: Any) -> None:
        """Validate the final URL after redirects to prevent SSRF via redirect.

        If the response URL differs from the request URL, validate the
        redirect target against blocked IP ranges.
        """
        if not hasattr(response, 'url') or response.url is None:
            return
        final_url = str(response.url)
        if final_url == url:
            return
        try:
            await async_validate_target_url(final_url, own_hosts=self._own_hosts)
        except (ValueError, Exception):
            safe_url = _sanitize_url_for_error(final_url)
            raise SSRFError(
                f"redirect target blocked: {safe_url}",
                details={"initial_url": _sanitize_url_for_error(url),
                         "redirect_url": safe_url},
            )

    async def get(self, url: str, *, engine: str = "social",
                  params: Optional[Dict[str, Any]] = None,
                  extra_headers: Optional[Dict[str, str]] = None,
                  headers: Optional[Dict[str, str]] = None,
                  raw: bool = False,
                  timeout: Optional[float] = None,
                  impersonate: Optional[str] = None) -> Tuple[str, Any]:
        """GET with retries + backoff + proxy rotation + block detection.

        ``engine`` defaults to ``"social"`` for backward-compatibility with
        social scrapers and plugin engines that omit it.
        ``headers`` is accepted as an alias for ``extra_headers``.
        """
        if headers and not extra_headers:
            extra_headers = headers
        # SSRF + robots defenses apply only to user-controlled scrape targets.
        if engine == "scrape":
            try:
                await async_validate_target_url(
                    url, allow_private=self._allow_private_targets,
                    own_hosts=self._own_hosts)
            except ValueError as exc:
                raise SSRFError(str(exc), details={"url": url})
            if self._respect_robots:
                await self._enforce_robots(url)

        breaker_key = self._breaker_key(engine, url)
        if self.breaker.is_open(breaker_key):
            raise EngineBlockedError(
                f"engine '{engine}' circuit open (recent failures); cooling down",
                details={"engine": engine},
            )

        # Per-engine rate limiting
        await self.rate_limiter.acquire(engine)

        proxy = self._next_proxy()
        last_error: Optional[Exception] = None
        # Bound the whole retry sequence, not just each attempt. The adaptive
        # backoff is (2**attempt) * uniform(min, max), which for google is 3-7s
        # on the first retry alone and compounds past a minute across attempts;
        # an unbounded tail is indistinguishable to a caller from a hang.
        retry_budget_s = float(self.settings.get("scraping.retry_budget_seconds", 20.0))
        retry_deadline = time.monotonic() + retry_budget_s

        for attempt in range(self.retries + 1):
            try:
                request_kwargs: Dict[str, Any] = {
                    "params": params,
                    "engine": engine,
                    "extra_headers": extra_headers,
                    "proxy": proxy,
                }
                if timeout is not None:
                    request_kwargs["timeout"] = timeout
                if impersonate is not None:
                    request_kwargs["impersonate"] = impersonate
                response = await self._do_request(url, **request_kwargs)
            except (EngineBlockedError, EngineError, EngineTimeoutError):
                raise
            except httpx.TimeoutException:
                last_error = EngineTimeoutError(
                    f"timeout fetching {url}", details={"engine": engine, "attempt": attempt}
                )
            except Exception as exc:
                last_error = EngineError(
                    f"request failed: {exc}", details={"engine": engine, "attempt": attempt}
                )
            else:
                if proxy:
                    self.proxies.record_success(proxy)
                    try:
                        latency = getattr(response, '_latency_ms', 0)
                        self.proxies.record_cost(proxy, 0.0, latency)
                    except Exception:
                        pass
                try:
                    self._check_blocked(engine, url, response)
                except EngineBlockedError:
                    if proxy:
                        self.proxies.record_failure(proxy)
                    self.breaker.record_failure(breaker_key)
                    raise
                # Validate redirect target to prevent SSRF via redirect chain
                try:
                    await self._validate_response_url(url, response)
                except SSRFError:
                    raise
                except Exception:
                    pass  # non-critical; log but don't fail the request
                self.breaker.record_success(breaker_key)
                return (response.text, response)

            if proxy:
                self.proxies.record_failure(proxy)
            if attempt < self.retries:
                # Adaptive delay based on engine to avoid detection
                min_d, max_d = _ADAPTIVE_DELAYS.get(engine, (0.5, 2.0))
                delay = (2 ** attempt) * random.uniform(min_d, max_d)
                # Stop retrying once the sequence budget is spent rather than
                # sleeping past it: the caller gets the real error sooner.
                if time.monotonic() + delay > retry_deadline:
                    break
                await asyncio.sleep(delay)

        assert last_error is not None
        self.breaker.record_failure(breaker_key)
        raise last_error

    @staticmethod
    def _breaker_key(engine: str, url: str) -> str:
        """Scope the circuit breaker to one engine host.

        Social scrapers use several fallback hosts for the same platform
        (old.reddit, www.reddit, arctic-shift, fxtwitter, ...). Sharing one
        breaker key made a blocked first backend open the circuit for every
        healthy fallback, so key on the host as well as the engine name.
        """
        try:
            host = urllib.parse.urlparse(url).netloc.lower()
        except Exception:
            host = ""
        return f"{engine}@{host}" if host else engine

    async def post(self, url: str, *, engine: str = "social",
                   data: Optional[Dict[str, Any]] = None,
                   json: Optional[Dict[str, Any]] = None,
                   params: Optional[Dict[str, Any]] = None,
                   extra_headers: Optional[Dict[str, str]] = None,
                   headers: Optional[Dict[str, str]] = None) -> Tuple[str, Any]:
        """POST with retries + backoff + proxy rotation + block detection.

        Mirrors ``get()`` interface for backward-compatibility.
        """
        if headers and not extra_headers:
            extra_headers = headers

        breaker_key = self._breaker_key(engine, url)
        if self.breaker.is_open(breaker_key):
            raise EngineBlockedError(
                f"engine '{engine}' circuit open (recent failures); cooling down",
                details={"engine": engine},
            )

        await self.rate_limiter.acquire(engine)
        proxy = self._next_proxy()
        last_error: Optional[Exception] = None
        # Bound the whole retry sequence, not just each attempt. The adaptive
        # backoff is (2**attempt) * uniform(min, max), which for google is 3-7s
        # on the first retry alone and compounds past a minute across attempts;
        # an unbounded tail is indistinguishable to a caller from a hang.
        retry_budget_s = float(self.settings.get("scraping.retry_budget_seconds", 20.0))
        retry_deadline = time.monotonic() + retry_budget_s

        for attempt in range(self.retries + 1):
            try:
                response = await self._do_request_post(
                    url, data=data, json=json, params=params, engine=engine,
                    extra_headers=extra_headers, proxy=proxy,
                )
            except (EngineBlockedError, EngineError, EngineTimeoutError):
                raise
            except httpx.TimeoutException:
                last_error = EngineTimeoutError(
                    f"timeout posting {url}", details={"engine": engine, "attempt": attempt}
                )
            except Exception as exc:
                last_error = EngineError(
                    f"request failed: {exc}", details={"engine": engine, "attempt": attempt}
                )
            else:
                if proxy:
                    self.proxies.record_success(proxy)
                try:
                    self._check_blocked(engine, url, response)
                except EngineBlockedError:
                    if proxy:
                        self.proxies.record_failure(proxy)
                    self.breaker.record_failure(breaker_key)
                    raise
                try:
                    await self._validate_response_url(url, response)
                except SSRFError:
                    raise
                except Exception:
                    pass
                self.breaker.record_success(breaker_key)
                return (response.text, response)

            if proxy:
                self.proxies.record_failure(proxy)
            if attempt < self.retries:
                min_d, max_d = _ADAPTIVE_DELAYS.get(engine, (0.5, 2.0))
                delay = (2 ** attempt) * random.uniform(min_d, max_d)
                # Stop retrying once the sequence budget is spent rather than
                # sleeping past it: the caller gets the real error sooner.
                if time.monotonic() + delay > retry_deadline:
                    break
                await asyncio.sleep(delay)

        assert last_error is not None
        self.breaker.record_failure(breaker_key)
        raise last_error

    async def _do_request_post(self, url: str, *, data, json, params,
                                engine, extra_headers, proxy) -> Any:
        """Route POST request through curl_cffi or httpx."""
        if _CURL_CFFI_AVAILABLE:
            return await self._request_curl_post(url, data=data, json=json,
                                                  params=params, engine=engine,
                                                  extra_headers=extra_headers,
                                                  proxy=proxy)
        return await self._request_httpx_post(url, data=data, json=json,
                                               params=params, engine=engine,
                                               extra_headers=extra_headers,
                                               proxy=proxy)

    async def _request_curl_post(self, url, *, data, json, params, engine,
                                  extra_headers, proxy):
        """POST via curl_cffi."""
        session = await self._get_curl_session(engine)
        h = await self._headers(engine, extra_headers)
        body = _json.dumps(json) if json is not None else data
        content_type = "application/json" if json is not None else "application/x-www-form-urlencoded"
        h["Content-Type"] = content_type
        resp = await session.post(url, data=body, headers=h, params=params,
                                   proxies={"https": proxy, "http": proxy} if proxy else None,
                                   timeout=self.timeout)
        resp._latency_ms = getattr(resp, '_latency_ms', 0)
        return resp

    async def _request_httpx_post(self, url, *, data, json, params, engine,
                                   extra_headers, proxy):
        """POST via httpx."""
        h = await self._headers(engine, extra_headers)
        if proxy:
            # Reuse the pooled per-proxy client rather than paying a fresh
            # handshake for every POST.
            client = await self._proxy_client(proxy)
            return await client.post(url, data=data, json=json, params=params,
                                     headers=h)
        async with httpx.AsyncClient(
            timeout=self.timeout, follow_redirects=True, trust_env=False,
        ) as client:
            return await client.post(url, data=data, json=json, params=params,
                                     headers=h)

    async def _enforce_robots(self, url: str) -> None:
        """Best-effort robots.txt gate for user-supplied scrape targets.

        Fails *open* on network/parse errors (logs a warning) so legitimate
        scraping still works offline; only an explicit ``Disallow`` blocks the
        request, and only hard-blocks when ``strict_mode`` is enabled.
        """
        from urllib.parse import urlparse

        parsed = urlparse(url)
        host = parsed.netloc or parsed.hostname or ""
        if not host:
            return
        scheme = parsed.scheme or "https"
        now = time.time()
        cached = self._robots_cache.get(host)
        if cached is not None:
            allowed, expires = cached
            if expires > now:
                if not allowed and self._robots_strict:
                    raise ScrapeError(
                        f"robots.txt disallows scraping {host}",
                        status_code=403, details={"host": host},
                    )
                return
        if not self._robots_strict:
            # Non-strict robots checking is advisory only: never add a second
            # network round-trip (and multi-second timeout) to every scrape
            # just to log a rule we would not enforce anyway.
            return
        try:
            robots_url = f"{scheme}://{host}/robots.txt"
            import httpx as _httpx
            async with _httpx.AsyncClient(timeout=5.0, follow_redirects=True,
                                          trust_env=False) as c:
                resp = await c.get(robots_url)
            text = resp.text if resp.status_code == 200 else ""
        except Exception as exc:
            _ssrf_log.warning("robots.txt fetch failed; allowing",
                              extra={"host": host, "error": str(exc)})
            self._robots_cache[host] = (True, now + self._robots_cache_ttl)
            return

        allowed = _robots_path_allowed(
            _robots_rules_for(text, self.settings.robots_txt.get("user_agent", "")),
            parsed.path or "/",
        )
        self._robots_cache[host] = (allowed, now + self._robots_cache_ttl)
        if not allowed:
            _ssrf_log.info("robots.txt disallows path",
                           extra={"host": host, "path": parsed.path or "/"})
            if self._robots_strict:
                raise ScrapeError(
                    f"robots.txt disallows scraping {host}",
                    status_code=403, details={"host": host},
                )

    async def _do_request(self, url: str, *, params: Optional[Dict[str, Any]],
                          engine: str, extra_headers: Optional[Dict[str, str]],
                          proxy: Optional[str],
                          timeout: Optional[float] = None,
                          impersonate: Optional[str] = None) -> Any:
        """Route request through curl_cffi (preferred) or httpx (fallback)."""
        if _CURL_CFFI_AVAILABLE:
            return await self._request_curl(url, params=params, engine=engine,
                                            extra_headers=extra_headers, proxy=proxy,
                                            timeout=timeout, impersonate=impersonate)
        return await self._request_httpx(url, params=params, engine=engine,
                                         extra_headers=extra_headers, proxy=proxy,
                                         timeout=timeout)

    async def _request_curl(self, url: str, *, params: Optional[Dict[str, Any]],
                            engine: str, extra_headers: Optional[Dict[str, str]],
                            proxy: Optional[str],
                            timeout: Optional[float] = None,
                            impersonate: Optional[str] = None) -> Any:
        """Request via curl_cffi with TLS fingerprint impersonation."""
        session = await self._get_curl_session(engine, impersonate)
        headers = await self._headers(engine, extra_headers)
        # Simulate referer chain
        chain = _REFERER_CHAINS.get(engine, [])
        if chain:
            headers["Referer"] = chain[-1]

        start = time.monotonic()
        # Pass the timeout per request. Relying on the session-level value alone
        # has proven unreliable here, and an origin that never responds would
        # otherwise hang the caller indefinitely.
        resp = await session.get(url, params=params, headers=headers, proxy=proxy,
                                 timeout=timeout if timeout is not None else self.timeout)
        latency_ms = (time.monotonic() - start) * 1000

        # Update cookie jar from response
        set_cookies = resp.headers.get_list("set-cookie") if hasattr(resp.headers, 'get_list') else []
        if set_cookies:
            self.cookie_jar.update(engine, set_cookies)

        # Track proxy cost
        if proxy and self._db is not None:
            try:
                await self._db.proxy_cost_add(
                    proxy_url=proxy, latency_ms=latency_ms,
                    status=resp.status_code, cost=0.0, engine=engine,
                    success=resp.status_code < 400,
                )
            except Exception:
                pass

        # Build a response-like object for compatibility
        return _CurlResponseAdapter(resp)

    async def _proxy_client(self, proxy: str) -> httpx.AsyncClient:
        """A pooled AsyncClient for one proxy.

        Building a fresh `httpx.AsyncClient` per request threw away the
        connection pool, so every proxied request paid a new TCP and TLS
        handshake. Clients are cached per proxy and closed with the scraper.
        """
        async with self._proxy_clients_lock:
            existing = self._proxy_clients.get(proxy)
            if existing is not None and not existing.is_closed:
                return existing
            client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout, connect=10.0),
                follow_redirects=True,
                http2=_HTTP2_AVAILABLE,
                trust_env=False,
                proxy=proxy,
            )
            self._proxy_clients[proxy] = client
            return client

    async def _request_httpx(self, url: str, *, params: Optional[Dict[str, Any]],
                             engine: str, extra_headers: Optional[Dict[str, str]],
                             proxy: Optional[str],
                             timeout: Optional[float] = None) -> Any:
        """Request via httpx (fallback)."""
        client = await self.client()
        headers = await self._headers(engine, extra_headers)
        req_timeout = timeout if timeout is not None else self.timeout
        if proxy:
            proxy_client = await self._proxy_client(proxy)
            return await proxy_client.get(url, params=params, headers=headers, timeout=req_timeout)
        return await client.get(url, params=params, headers=headers, timeout=req_timeout)

    async def get_rendered(self, url: str, *, engine: str,
                           params: Optional[Dict[str, Any]] = None) -> str:
        """Browser-render a page (Playwright fallback for JS-heavy/blocked pages)."""
        from urllib.parse import urlencode

        target = url + ("?" + urlencode(params) if params else "")
        if self.browser_fallback is None:
            raise EngineBlockedError(
                "browser fallback disabled (set scraping.browser_fallback: true and "
                "install 'jiro-search[browser]')",
                details={"engine": engine},
            )
        try:
            html = await self.browser_fallback.fetch(target)
        except Exception as exc:
            raise EngineBlockedError(
                f"browser fallback failed for {engine}: {exc}",
                details={"engine": engine},
            ) from exc
        return html

    @staticmethod
    def _check_blocked(engine: str, url: str, response: Any) -> None:
        if response.status_code in (403, 429):
            raise EngineBlockedError(
                f"engine '{engine}' returned HTTP {response.status_code}",
                details={"engine": engine, "status": response.status_code, "url": url},
            )
        if response.status_code >= 400:
            raise EngineError(
                f"engine '{engine}' returned HTTP {response.status_code}",
                details={"engine": engine, "status": response.status_code},
            )
        markers = BLOCK_MARKERS.get(engine, ())
        if markers:
            body = response.text[:200_000].lower()
            if any(m in body for m in markers):
                raise EngineBlockedError(
                    f"engine '{engine}' served a bot-wall (captcha/anomaly) page",
                    details={"engine": engine, "status": response.status_code},
                )


class _CurlResponseAdapter:
    """Adapter to make curl_cffi responses compatible with httpx-like interface."""

    def __init__(self, resp: Any) -> None:
        self._resp = resp

    @property
    def status_code(self) -> int:
        return self._resp.status_code

    @property
    def text(self) -> str:
        if isinstance(self._resp.text, bytes):
            return self._resp.text.decode("utf-8", errors="replace")
        return self._resp.text

    @property
    def headers(self) -> Any:
        return self._resp.headers

    @property
    def content(self) -> bytes:
        return self._resp.content

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            message = f"HTTP {self.status_code} for url (curl path)"
            if httpx is not None:
                request = httpx.Request("GET", getattr(self._resp, "url", "") or "http://localhost")
                raise httpx.HTTPStatusError(
                    message, request=request, response=httpx.Response(self.status_code, request=request)
                )
            raise RuntimeError(message)

    def json(self) -> Any:
        import json as _json

        return _json.loads(self.text)


def parse_html(html: str) -> HTMLParser:
    return HTMLParser(html)


def _robots_rules_for(robots_text: str, user_agent: str) -> List[Tuple[str, str]]:
    """Parse robots.txt and return allow/disallow rules for the given UA.

    Only the most recently activated matching group is used (robots.txt
    semantics: a specific UA group overrides the ``*`` group).
    """
    ua = (user_agent or "").lower()
    rules: List[Tuple[str, str]] = []
    active = False
    saw_matching = False
    for raw_line in robots_text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field, _, value = line.partition(":")
        field = field.strip().lower()
        value = value.strip()
        if field == "user-agent":
            low_ua = value.lower()
            matches = (low_ua == "*" or low_ua in ua or ua in low_ua)
            if matches and not saw_matching:
                active, rules, saw_matching = True, [], True
            elif matches and saw_matching:
                active, rules = True, []
            else:
                active = False
        elif active and field in ("disallow", "allow"):
            rules.append(("allow" if field == "allow" else "disallow", value))
    return rules


def _robots_path_allowed(rules: List[Tuple[str, str]], path: str) -> bool:
    """Apply collected allow/disallow rules to a concrete path."""
    allowed = True
    for kind, pattern in rules:
        if not pattern:
            continue
        if _robots_match(pattern, path):
            allowed = (kind == "allow")
    return allowed


def _robots_match(pattern: str, path: str) -> bool:
    """Wildcard-ish robots pattern match (``*`` = any sequence)."""
    if pattern == "":
        return True
    if pattern.startswith("/"):
        pat = pattern
    else:
        pat = "/" + pattern
    # Build a regex: escape, then turn \* into .*
    import re as _re
    rx = _re.escape(pat).replace(r"\*", ".*")
    return _re.match(rx, path) is not None


def normalize_url(raw: str) -> str:
    """Clean engine redirect wrappers (Bing /ck/a) and URL entities."""
    import base64
    import re
    raw = raw.strip()
    m = re.match(r"https?://www\.bing\.com/ck/a\?(.*)", raw)
    if m:
        query = dict(pair.split("=", 1) for pair in m.group(1).split("&") if "=" in pair)
        encoded = query.get("u", "")
        if encoded.startswith("a1"):
            data = encoded[2:].rstrip("=")
            pad = (-len(data)) % 4
            try:
                decoded = base64.b64decode(data + "=" * pad, validate=True).decode("utf-8", "ignore")
                if decoded:
                    return decoded
            except Exception:
                try:
                    decoded = base64.b64decode(data).decode("utf-8", "ignore")
                    if decoded:
                        return decoded
                except Exception:
                    pass
        return raw
    return raw
