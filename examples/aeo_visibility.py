#!/usr/bin/env python3
"""Measure brand visibility across search engines with a running Jiro server.

This is the starter behind docs/answer-engine-visibility.md. It uses only the
standard library and Jiro's public /search endpoint.

    python examples/aeo_visibility.py "acme analytics" \
        --domains acme.com --engines google,bing,brave --json
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from typing import Any, Dict, Iterable, List
from urllib.parse import urlparse

DEFAULT_ENGINES = ("google", "bing", "brave")


def _results(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    return payload.get("organic_results") or payload.get("results") or []


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def _owned(url: str, domains: Iterable[str]) -> bool:
    host = _host(url)
    return any(host == d or host.endswith("." + d) for d in domains if d)


def summarize_engine(
    engine: str,
    payload: Dict[str, Any],
    brand: str,
    domains: Iterable[str],
    limit: int = 5,
) -> Dict[str, Any]:
    """Turn one /search response into visibility counts and top URLs."""
    brand_lower = brand.strip().lower()
    rows = _results(payload)
    mentions = 0
    owned = 0
    top: List[Dict[str, str]] = []

    for row in rows:
        title = str(row.get("title") or "")
        snippet = str(row.get("snippet") or "")
        link = str(row.get("link") or row.get("url") or "")
        if brand_lower and brand_lower in f"{title} {snippet}".lower():
            mentions += 1
        if _owned(link, domains):
            owned += 1
        if link and len(top) < limit:
            top.append({"title": title, "url": link})

    return {
        "engine": engine,
        "ok": True,
        "results": len(rows),
        "brand_mentions": mentions,
        "owned_results": owned,
        "top_urls": top,
        "error": None,
    }


def search(
    endpoint: str,
    engine: str,
    query: str,
    limit: int,
    api_key: str = "",
    timeout: float = 30.0,
) -> Dict[str, Any]:
    body = json.dumps({"q": query, "engine": engine, "num": limit}).encode()
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key
    request = urllib.request.Request(
        endpoint.rstrip("/") + "/search", data=body, headers=headers, method="POST"
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def run(args: argparse.Namespace) -> Dict[str, Any]:
    domains = [d.strip().lower() for d in (args.domains or "").split(",") if d.strip()]
    engines = [e.strip().lower() for e in (args.engines or "").split(",") if e.strip()]
    report: Dict[str, Any] = {
        "query": args.query,
        "brand": args.brand or args.query,
        "domains": domains,
        "engines": [],
    }
    for engine in engines:
        try:
            payload = search(args.endpoint, engine, args.query, args.limit, args.api_key)
        except urllib.error.HTTPError as exc:
            report["engines"].append({
                "engine": engine, "ok": False, "results": 0,
                "brand_mentions": 0, "owned_results": 0,
                "top_urls": [], "error": f"HTTP {exc.code}",
            })
            continue
        except Exception as exc:  # noqa: BLE001 - report, do not abort the sweep
            report["engines"].append({
                "engine": engine, "ok": False, "results": 0,
                "brand_mentions": 0, "owned_results": 0,
                "top_urls": [], "error": str(exc),
            })
            continue
        report["engines"].append(
            summarize_engine(engine, payload, report["brand"], domains, args.limit)
        )
    return report


def render(report: Dict[str, Any]) -> str:
    lines = [
        f"Query: {report['query']}",
        f"Brand: {report['brand']}",
        f"Owned domains: {', '.join(report['domains']) or '(none)'}",
        "",
        "| Engine | Results | Brand mentions | Owned results | Status |",
        "|---|---:|---:|---:|---|",
    ]
    for row in report["engines"]:
        status = "ok" if row["ok"] else (row["error"] or "failed")
        lines.append(
            f"| {row['engine']} | {row['results']} | {row['brand_mentions']} "
            f"| {row['owned_results']} | {status} |"
        )
    usable = [r for r in report["engines"] if r["ok"]]
    if usable:
        mentions = sum(r["brand_mentions"] for r in usable)
        results = sum(r["results"] for r in usable)
        share = (mentions / results * 100) if results else 0.0
        lines += ["", f"Share of voice: {share:.1f}% ({mentions}/{results} results)"]
    return "\n".join(lines)


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query", help="Query to test, e.g. 'best search api'")
    parser.add_argument("--brand", default="", help="Brand string to count (default: query)")
    parser.add_argument("--domains", default="", help="Comma-separated owned domains")
    parser.add_argument(
        "--engines", default=",".join(DEFAULT_ENGINES),
        help=f"Comma-separated engines (default: {','.join(DEFAULT_ENGINES)})",
    )
    parser.add_argument("--limit", type=int, default=10, help="Results per engine")
    parser.add_argument("--endpoint", default="http://127.0.0.1:8000", help="Jiro base URL")
    parser.add_argument("--api-key", default="", help="X-API-Key for a secured server")
    parser.add_argument("--json", action="store_true", help="Print JSON instead of a table")
    args = parser.parse_args(argv)

    report = run(args)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(render(report))
    return 0 if any(row["ok"] for row in report["engines"]) else 1


if __name__ == "__main__":
    sys.exit(main())
