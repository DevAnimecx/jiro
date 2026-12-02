"""Benchmark runner: 100 queries, two passes, honest percentiles.

The runner is transport-agnostic. ``HttpBenchClient`` talks to a running Jiro
server; ``SyntheticClient`` exercises the harness offline and is labelled as
synthetic in the report. Neither invents citations or accuracy.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Protocol, Sequence

import httpx


def percentile(values: Sequence[float], pct: float) -> float:
    """Nearest-rank percentile."""
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = max(0, min(len(ordered) - 1,
                       int(round((pct / 100) * len(ordered) + 0.5)) - 1))
    return ordered[index]


@dataclass
class QueryOutcome:
    id: str
    q: str
    latency_ms: float
    ok: bool
    cached: bool = False
    accuracy: Optional[bool] = None
    error: str = ""
    urls: List[str] = field(default_factory=list)


@dataclass
class BenchReport:
    backend: str
    queries: int
    concurrency: int
    passes: int
    outcomes: List[QueryOutcome]
    started_at: str
    elapsed_s: float
    cost_usd: float = 0.0

    @property
    def latencies(self) -> List[float]:
        return [outcome.latency_ms for outcome in self.outcomes if outcome.ok]

    @property
    def p50(self) -> float:
        return percentile(self.latencies, 50)

    @property
    def p95(self) -> float:
        return percentile(self.latencies, 95)

    @property
    def p99(self) -> float:
        return percentile(self.latencies, 99)

    @property
    def cache_hit_rate(self) -> float:
        # The runner only marks ``cached`` on the second pass.
        marked = [o for o in self.outcomes if o.cached]
        attempted = [o for o in self.outcomes if o.id.endswith(":2")]
        return (len(marked) / len(attempted)) if attempted else 0.0

    @property
    def accuracy(self) -> Optional[float]:
        checked = [o for o in self.outcomes if o.accuracy is not None]
        if not checked:
            return None
        return sum(1 for o in checked if o.accuracy) / len(checked)

    @property
    def avg_citations(self) -> float:
        """Mean number of source URLs returned per successful query."""
        ok = [o for o in self.outcomes if o.ok]
        if not ok:
            return 0.0
        return sum(len(o.urls) for o in ok) / len(ok)

    @property
    def errors(self) -> int:
        return sum(1 for outcome in self.outcomes if not outcome.ok)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": 1,
            "backend": self.backend,
            "queries": self.queries,
            "concurrency": self.concurrency,
            "passes": self.passes,
            "started_at": self.started_at,
            "elapsed_s": round(self.elapsed_s, 3),
            "latency_ms": {
                "p50": round(self.p50, 2),
                "p95": round(self.p95, 2),
                "p99": round(self.p99, 2),
            },
            "cache_hit_rate": round(self.cache_hit_rate, 3),
            "avg_citations": round(self.avg_citations, 2),
            "accuracy": (None if self.accuracy is None
                         else round(self.accuracy, 3)),
            "cost_usd": round(self.cost_usd, 6),
            "errors": self.errors,
            "outcomes": [
                {
                    "id": o.id,
                    "q": o.q,
                    "latency_ms": round(o.latency_ms, 2),
                    "ok": o.ok,
                    "cached": o.cached,
                    "accuracy": o.accuracy,
                    "error": o.error,
                    "urls": o.urls[:5],
                }
                for o in self.outcomes
            ],
        }


class BenchClient(Protocol):
    backend: str

    async def search(self, q: str, *, fresh: bool) -> Dict[str, Any]:
        ...

    async def close(self) -> None:
        ...


class HttpBenchClient:
    """Calls a running Jiro server over HTTP."""

    backend = "http"

    def __init__(self, base_url: str, *, api_key: str = "", engine: str = "auto",
                 timeout: float = 60.0, num: int = 5) -> None:
        headers = {"Accept": "application/json"}
        if api_key:
            headers["X-API-Key"] = api_key
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), headers=headers, timeout=timeout)
        self.engine = engine
        self.num = num

    async def search(self, q: str, *, fresh: bool) -> Dict[str, Any]:
        response = await self._client.get(
            "/search.json",
            params={"q": q, "num": self.num, "engine": self.engine,
                    "fresh": "true" if fresh else "false"},
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("search response was not a JSON object")
        return payload

    async def close(self) -> None:
        await self._client.aclose()


class SyntheticClient:
    """Offline harness check. Not a measurement of the web."""

    backend = "synthetic"

    def __init__(self, *, simulate_ms: float = 0.0) -> None:
        self.simulate_ms = max(0.0, simulate_ms)

    async def search(self, q: str, *, fresh: bool) -> Dict[str, Any]:
        if self.simulate_ms:
            await asyncio.sleep(self.simulate_ms / 1000)
        else:
            await asyncio.sleep(0)
        return {
            "search_metadata": {"cached": not fresh, "engine": "synthetic"},
            "organic_results": [
                {"position": 1, "title": q, "link": "https://synthetic.test/1",
                 "snippet": q},
            ],
        }

    async def close(self) -> None:
        return None


def _urls(payload: Dict[str, Any]) -> List[str]:
    results = payload.get("organic_results") or []
    urls: List[str] = []
    for item in results:
        if isinstance(item, dict):
            link = str(item.get("link") or item.get("url") or "")
            if link:
                urls.append(link)
    return urls


def _matches(urls: Sequence[str], expect: str) -> Optional[bool]:
    if not expect:
        return None
    needle = expect.lower().strip()
    return any(needle in url.lower() for url in urls)


async def run_benchmark(
    client: BenchClient,
    queries: Sequence[Dict[str, str]],
    *,
    concurrency: int = 4,
    passes: int = 2,
) -> BenchReport:
    """Run every query ``passes`` times, then report latency and cache rate.

    Pass 1 is forced fresh (``fresh=true``) so a warm cache cannot hide engine
    latency. Pass 2 reuses the cache, which is what produces the hit rate.
    """
    started_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    started = time.perf_counter()
    semaphore = asyncio.Semaphore(max(1, int(concurrency)))
    outcomes: List[QueryOutcome] = []

    async def one(item: Dict[str, str], pass_no: int) -> QueryOutcome:
        q = item["q"]
        query_id = f"{item.get('id', q)}:{pass_no}"
        async with semaphore:
            began = time.perf_counter()
            try:
                payload = await client.search(q, fresh=pass_no == 1)
                elapsed = (time.perf_counter() - began) * 1000
                urls = _urls(payload)
                metadata = payload.get("search_metadata") or {}
                accuracy = (None if getattr(client, "backend", "") == "synthetic"
                            else _matches(urls, item.get("expect", "")))
                return QueryOutcome(
                    id=query_id,
                    q=q,
                    latency_ms=elapsed,
                    ok=True,
                    cached=bool(metadata.get("cached")) and pass_no > 1,
                    accuracy=accuracy,
                    urls=urls,
                )
            except Exception as exc:
                elapsed = (time.perf_counter() - began) * 1000
                return QueryOutcome(
                    id=query_id, q=q, latency_ms=elapsed, ok=False,
                    error=str(exc)[:300])

    for pass_no in range(1, max(1, int(passes)) + 1):
        results = await asyncio.gather(
            *[one(item, pass_no) for item in queries],
            return_exceptions=False,
        )
        outcomes.extend(results)

    elapsed_s = time.perf_counter() - started
    return BenchReport(
        backend=getattr(client, "backend", "unknown"),
        queries=len(queries),
        concurrency=max(1, int(concurrency)),
        passes=max(1, int(passes)),
        outcomes=outcomes,
        started_at=started_at,
        elapsed_s=elapsed_s,
        cost_usd=0.0,
    )


def write_json(report: BenchReport, path: str) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(report.to_dict(), handle, indent=2, ensure_ascii=False)
        handle.write("\n")


__all__ = [
    "BenchClient",
    "BenchReport",
    "HttpBenchClient",
    "QueryOutcome",
    "SyntheticClient",
    "percentile",
    "run_benchmark",
    "write_json",
]
