"""BYOK proxy manager.

Supports:
* Custom HTTP/SOCKS5 proxies — a single URL or a comma-separated rotating list.
* Provider presets (BrightData, Oxylabs, ScraperAPI, ZenRows) — construct the
  proxy endpoint from ``provider`` + ``api_key`` automatically.

The manager rotates endpoints per request and tracks per-endpoint failures so
the scraper can skip unhealthy proxies (circuit-style).
"""

from __future__ import annotations

import random
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from jiro.config import Settings

PROVIDER_TEMPLATES: Dict[str, str] = {
    # {api_key} is substituted; {user}/{pass} forms use auth placeholders.
    "brightdata": "http://brd-customer-{api_key}:{api_key}@brd.superproxy.io:33335",
    "oxylabs": "http://customer-{api_key}:{api_key}@pr.oxylabs.io:7777",
    "scraperapi": "http://scraperapi:{api_key}@proxy-server.scraperapi.com:8001",
    "zenrows": "http://{api_key}@proxy.zenrows.com:8001",
    "smartproxy": "http://user-{api_key}:{api_key}@gate.smartproxy.com:7000",
}

PROVIDER_NAMES = sorted(PROVIDER_TEMPLATES)


class ProxyManager:
    """Resolves and rotates proxies from config."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._failures: Dict[str, int] = {}
        self._cooldown_until: Dict[str, float] = {}
        self._index = 0
        cfg = self.settings.proxy
        self._strategy = cfg.get("rotation_strategy", "round_robin")
        self._failure_threshold = max(1, int(cfg.get("failure_threshold", 3)))
        self._cooldown_seconds = max(1, int(cfg.get("cooldown_seconds", 120)))
        self._list_cache: Optional[Tuple[str, float, Tuple[str, ...]]] = None
        # Cost tracking
        self._costs: Dict[str, List[float]] = {}
        self._latencies: Dict[str, List[float]] = {}

    # ------------------------------------------------------------------ config
    @property
    def enabled(self) -> bool:
        cfg = self.settings.proxy
        return bool(cfg.get("enabled", False))

    def configured_urls(self) -> List[str]:
        """Raw proxy URLs from config, a list file, or a provider preset.

        ``proxy.list_file`` points at a newline-separated list (``#`` comments
        allowed). Jiro never downloads a list on its own: the operator decides
        which endpoints to trust.
        """
        cfg = self.settings.proxy
        provider = (cfg.get("provider") or "").strip().lower()
        api_key = (cfg.get("api_key") or "").strip()
        url = (cfg.get("url") or "").strip()
        urls: List[str] = []
        if provider in PROVIDER_TEMPLATES and api_key:
            urls.append(PROVIDER_TEMPLATES[provider].format(api_key=api_key))
        if url:
            urls.extend(u.strip() for u in url.split(",") if u.strip())
        urls.extend(self._list_file_urls(str(cfg.get("list_file") or "")))
        # Preserve order, drop duplicates.
        return list(dict.fromkeys(urls))

    def _list_file_urls(self, path_text: str) -> List[str]:
        if not path_text:
            return []
        path = Path(path_text).expanduser()
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return []
        key = str(path)
        if (self._list_cache is not None and self._list_cache[0] == key
                and self._list_cache[1] == mtime):
            return list(self._list_cache[2])
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        urls = tuple(
            line.strip() for line in lines
            if line.strip() and not line.lstrip().startswith("#")
        )
        self._list_cache = (key, mtime, urls)
        return list(urls)

    def healthy_urls(self) -> List[str]:
        now = time.time()
        return [
            u for u in self.configured_urls()
            if self._cooldown_until.get(u, 0) < now
        ]

    def next(self) -> Optional[str]:
        """Next healthy proxy URL using configured strategy, or None if none configured."""
        if not self.enabled:
            return None
        urls = self.healthy_urls()
        if not urls:
            return None
        if self._strategy == "random":
            return random.choice(urls)
        if self._strategy == "least_failures":
            return min(urls, key=lambda u: self._failures.get(u, 0))
        # round_robin (default)
        url = urls[self._index % len(urls)]
        self._index += 1
        return url

    def record_failure(self, url: str) -> None:
        self._failures[url] = self._failures.get(url, 0) + 1
        if self._failures[url] >= self._failure_threshold:
            self._cooldown_until[url] = time.time() + self._cooldown_seconds

    def record_success(self, url: str) -> None:
        self._failures.pop(url, None)
        self._cooldown_until.pop(url, None)

    async def check_health(self, *, probe_url: str = "https://example.com",
                           timeout: float = 8.0) -> Dict[str, Any]:
        """Probe every configured proxy and update the circuit state.

        This is opt-in: call it from an operator command or a scheduled job.
        The default scrape path does not pay for a probe per request.
        """
        import httpx

        results: Dict[str, Any] = {}
        for url in self.configured_urls():
            started = time.perf_counter()
            try:
                async with httpx.AsyncClient(
                    proxy=url, timeout=timeout, follow_redirects=False
                ) as client:
                    response = await client.get(probe_url)
                elapsed = (time.perf_counter() - started) * 1000
                ok = response.status_code < 400
            except Exception as exc:
                elapsed = (time.perf_counter() - started) * 1000
                ok = False
                results[self._redact(url)] = {
                    "ok": False,
                    "error": str(exc)[:200],
                    "latency_ms": round(elapsed, 1),
                }
                self.record_failure(url)
                continue
            if ok:
                self.record_success(url)
                self.record_cost(url, 0.0, elapsed)
            else:
                self.record_failure(url)
            results[self._redact(url)] = {
                "ok": ok,
                "status_code": response.status_code,
                "latency_ms": round(elapsed, 1),
            }
        return results

    def record_cost(self, url: str, cost: float, latency_ms: float) -> None:
        """Track proxy cost and latency."""
        if url not in self._costs:
            self._costs[url] = []
            self._latencies[url] = []
        self._costs[url].append(cost)
        self._latencies[url].append(latency_ms)
        # Keep only last 100 entries per proxy
        if len(self._costs[url]) > 100:
            self._costs[url] = self._costs[url][-100:]
            self._latencies[url] = self._latencies[url][-100:]

    def cost_info(self, url: Optional[str] = None) -> Dict[str, Any]:
        """Return cost statistics for a proxy or all proxies."""
        if url:
            costs = self._costs.get(url, [])
            latencies = self._latencies.get(url, [])
            return {
                "url": self._redact(url),
                "total_cost": round(sum(costs), 6),
                "total_requests": len(costs),
                "avg_cost": round(sum(costs) / len(costs), 6) if costs else 0,
                "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0,
                "failures": self._failures.get(url, 0),
            }
        # Aggregate all proxies
        all_costs = sum(self._costs.values(), [])
        all_latencies = sum(self._latencies.values(), [])
        return {
            "total_cost": round(sum(all_costs), 6),
            "total_requests": len(all_costs),
            "avg_cost": round(sum(all_costs) / len(all_costs), 6) if all_costs else 0,
            "avg_latency_ms": round(sum(all_latencies) / len(all_latencies), 1) if all_latencies else 0,
            "total_failures": sum(self._failures.values()),
        }

    def info(self) -> Dict[str, Any]:
        urls = self.configured_urls()
        return {
            "enabled": self.enabled,
            "providers": PROVIDER_NAMES,
            "endpoints": [self._redact(u) for u in urls],
            "healthy": len(self.healthy_urls()),
            "rotation_strategy": self._strategy,
            "health_check": self.settings.proxy.get("health_check", False),
            "failure_threshold": self._failure_threshold,
            "cooldown_seconds": self._cooldown_seconds,
            "cooling_down": [
                self._redact(url) for url, until in self._cooldown_until.items()
                if until >= time.time()
            ],
            "cost": self.cost_info(),
        }

    @staticmethod
    def _redact(url: str) -> str:
        from urllib.parse import urlsplit, urlunsplit
        parts = urlsplit(url)
        if parts.username or parts.password:
            return urlunsplit((parts.scheme, f"{parts.hostname}:{parts.port or ''}",
                               parts.path, parts.query, parts.fragment))
        return url
