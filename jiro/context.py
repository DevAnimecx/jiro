"""Budgeted context assembly: search, filter, optionally read, then fit a budget.

``POST /context`` and the MCP ``get_context`` tool both call
:func:`build_context`. The goal is one call that answers "give me the web about
X, sized for my model" instead of making an agent chain ``search`` and
``scrape`` itself and then guess how much text fits.

Budgeting is approximate. ``estimate_tokens`` uses tiktoken when it loads and a
chars/4 estimator when it does not, so the number is a bound to plan with, not
a billing unit.
"""

from __future__ import annotations

import asyncio
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from jiro.log import get_logger
from jiro.models import SearchRequest
from jiro.parametric.compress import (
    estimate_tokens,
    tokenizer_name,
    truncate_text,
)
from jiro.search.filters import FilterConfig, SearchFilter
from jiro.search.highlights import extract_highlights_from_content

log = get_logger("jiro.context")

#: How many page reads run at once. Search engines serve a handful; going
#: wider mostly increases the chance of a rate-limit block.
FETCH_CONCURRENCY = 4

#: Tokens reserved for the ``---`` separators between context blocks.
SEPARATOR_TOKENS = 3

_RELATIVE_DATE = re.compile(
    r"(\d+)\s*(minute|hour|day|week|month|year)s?\s+ago", re.IGNORECASE
)
_DATE_FORMATS = (
    "%Y-%m-%d",
    "%b %d, %Y",
    "%B %d, %Y",
    "%d %b %Y",
    "%d %B %Y",
    "%m/%d/%Y",
)


def parse_result_date(value: Any) -> Optional[date]:
    """Best-effort parse of the many date shapes SERPs use.

    Engines return ISO timestamps, ``Nov 29, 2026``, ``2 days ago`` and
    occasionally nothing. Returning ``None`` is honest: the caller can decide
    whether an undated result is acceptable, and this module reports the count.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None

    relative = _RELATIVE_DATE.search(text)
    if relative:
        amount = int(relative.group(1))
        unit = relative.group(2).lower()
        delta = {
            "minute": timedelta(minutes=amount),
            "hour": timedelta(hours=amount),
            "day": timedelta(days=amount),
            "week": timedelta(weeks=amount),
            "month": timedelta(days=30 * amount),
            "year": timedelta(days=365 * amount),
        }[unit]
        return (datetime.now(timezone.utc) - delta).date()

    lowered = text.lower()
    if lowered in ("today", "just now", "now"):
        return datetime.now(timezone.utc).date()
    if lowered == "yesterday":
        return datetime.now(timezone.utc).date() - timedelta(days=1)

    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def time_range_for(fresh_days: Optional[int]) -> str:
    """Map a day window onto the engine's coarse ``time_range`` filter.

    The engine filter is a pre-filter; the exact day window is applied again
    after the response, because ``week`` means seven days to Bing and whatever
    it likes to the next engine.
    """
    if fresh_days is None:
        return "any"
    if fresh_days <= 1:
        return "day"
    if fresh_days <= 7:
        return "week"
    if fresh_days <= 31:
        return "month"
    if fresh_days <= 365:
        return "year"
    return "any"


def _window(
    fresh_days: Optional[int],
    start_date: Optional[str],
    end_date: Optional[str],
) -> Tuple[Optional[date], Optional[date]]:
    start = datetime.strptime(start_date, "%Y-%m-%d").date() if start_date else None
    end = datetime.strptime(end_date, "%Y-%m-%d").date() if end_date else None
    if fresh_days is not None:
        derived = datetime.now(timezone.utc).date() - timedelta(days=fresh_days)
        start = max(start, derived) if start else derived
    return start, end


def _in_window(published: Optional[date], start: Optional[date],
               end: Optional[date]) -> bool:
    if published is None:
        return True
    if start is not None and published < start:
        return False
    if end is not None and published > end:
        return False
    return True


def _header(index: int, source: Dict[str, Any]) -> str:
    lines = [f"[{index}] {source.get('title') or source.get('link') or 'Untitled'}"]
    if source.get("link"):
        lines.append(str(source["link"]))
    if source.get("date"):
        lines.append(f"Published: {source['date']}")
    return "\n".join(lines)


def _excerpt(query: str, source: Dict[str, Any], body_budget: int) -> str:
    """Pick the passages most related to the query, then fit the budget."""
    content = source.get("_content") or ""
    if content:
        # The highlight helper works in characters. Asking for a little more
        # than the token budget leaves truncate_text a clean paragraph to cut.
        chars = max(200, body_budget * 4)
        passages = extract_highlights_from_content(
            query, content, max_chars=chars, max_snippets=6
        )
        text = "\n\n".join(passages) if passages else content
    else:
        text = source.get("snippet") or ""
    return truncate_text(text, body_budget)


async def _fetch_content(client: Any, url: str, timeout: float) -> Tuple[str, Optional[str]]:
    """Read one page. Returns ``(content, error)``; never raises."""
    from jiro.extract import scrape_url

    if client is None:
        return "", "no_scrape_client"
    try:
        payload = await asyncio.wait_for(
            scrape_url(url, client, fmt="markdown", include_metadata=False),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        return "", "timeout"
    except Exception as exc:  # one bad page must not fail the whole context
        log.debug("context page fetch failed",
                  extra={"url": url, "error": str(exc)})
        return "", type(exc).__name__
    if not isinstance(payload, dict):
        return "", "unexpected_scrape_payload"
    return str(payload.get("content") or ""), None


async def build_context(
    query: str,
    *,
    orchestrator: Any,
    client: Any = None,
    token_budget: int = 4000,
    max_sources: int = 8,
    engine: str = "auto",
    search_type: str = "web",
    location: str = "us",
    language: str = "en",
    fetch_pages: bool = True,
    max_fetch: int = 5,
    fetch_timeout: float = 15.0,
    fresh_days: Optional[int] = None,
    include_domains: Optional[List[str]] = None,
    exclude_domains: Optional[List[str]] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> Dict[str, Any]:
    """Search, shape the results into ``token_budget`` tokens, and cite them."""
    started = time.perf_counter()
    settings = getattr(orchestrator, "settings", None)
    warnings: List[str] = []

    if settings is None:
        raise ValueError("orchestrator has no settings")

    start, end = _window(fresh_days, start_date, end_date)
    request = SearchRequest(
        q=query,
        engine=engine,
        type=search_type,
        location=location,
        language=language,
        num=min(max(max_sources * 2, max_sources), 50),
        time_range=time_range_for(fresh_days),
        start_date=start_date,
        end_date=end_date,
        include_domains=include_domains,
        exclude_domains=exclude_domains,
    )
    result = await orchestrator.search(request)
    meta = result.search_metadata or {}

    raw = [item.model_dump() for item in result.organic_results]
    domain_filter = SearchFilter(
        FilterConfig(
            include_domains=include_domains,
            exclude_domains=exclude_domains,
        ),
        settings,
    )
    domain_allowed = domain_filter.filter(raw)

    kept: List[Dict[str, Any]] = []
    dropped_dates = 0
    undated = 0
    for item in domain_allowed:
        published = parse_result_date(item.get("date"))
        if published is None:
            undated += 1
        if not _in_window(published, start, end):
            dropped_dates += 1
            continue
        item["_published"] = published
        kept.append(item)

    if dropped_dates:
        warnings.append(
            f"{dropped_dates} result(s) dropped by the date window; "
            f"{undated} result(s) had no parseable date and were kept"
        )

    sources = kept[:max_sources]
    if not sources:
        warnings.append("no results matched the query and filters")

    # Read pages only for sources that can still fit in the budget.
    if fetch_pages and client is not None and sources:
        limit = max(0, min(max_fetch, len(sources)))
        semaphore = asyncio.Semaphore(FETCH_CONCURRENCY)

        async def _one(source: Dict[str, Any]) -> None:
            async with semaphore:
                content, error = await _fetch_content(
                    client, source.get("link") or "", fetch_timeout
                )
            source["_content"] = content
            source["_fetch_error"] = error

        await asyncio.gather(*(_one(source) for source in sources[:limit]))

    candidates = [
        source for source in sources
        if source.get("_content") or source.get("snippet")
    ]
    omitted = len(sources) - len(candidates)

    available = max(0, token_budget - SEPARATOR_TOKENS * max(1, len(candidates)))
    blocks: List[str] = []
    rendered: List[Dict[str, Any]] = []
    used = 0

    for index, source in enumerate(candidates, start=1):
        left = len(candidates) - index + 1
        remaining = available - used
        header = _header(index, source)
        header_cost = estimate_tokens(header)
        if remaining <= header_cost + 8:
            break

        share = remaining // max(1, left)
        body_budget = max(8, share - header_cost)
        body = _excerpt(query, source, body_budget)
        if not body:
            continue

        block = f"{header}\n\n{body}"
        cost = estimate_tokens(block) + SEPARATOR_TOKENS
        if cost > remaining:
            body = truncate_text(body, max(8, remaining - header_cost - SEPARATOR_TOKENS))
            block = f"{header}\n\n{body}" if body else ""
            cost = estimate_tokens(block) + SEPARATOR_TOKENS if block else 0
        if not block or cost > remaining:
            break

        blocks.append(block)
        used += cost
        content_tokens = estimate_tokens(body)
        rendered.append({
            "position": source.get("position"),
            "title": source.get("title") or "",
            "url": source.get("link") or "",
            "date": source.get("date"),
            "tokens": content_tokens,
            "truncated": content_tokens < estimate_tokens(
                source.get("_content") or source.get("snippet") or ""
            ),
            "fetched": bool(source.get("_content")),
            "fetch_error": source.get("_fetch_error"),
        })

    context = "\n\n---\n\n".join(blocks)
    # The per-block estimate is close but not exact; drop the tail rather than
    # return a context that is over the budget the caller asked for.
    while blocks and estimate_tokens(context) > token_budget:
        blocks.pop()
        rendered.pop()
        context = "\n\n---\n\n".join(blocks)
    used = estimate_tokens(context)

    if omitted:
        warnings.append(f"{omitted} source(s) had no snippet or readable page")
    if token_budget >= 200 and used < token_budget // 2 and blocks:
        warnings.append("budget not filled: the selected sources were short")

    latency_ms = round((time.perf_counter() - started) * 1000, 1)
    return {
        "query": query,
        "context": context,
        "sources": rendered,
        "budget": {
            "requested": token_budget,
            "used": used,
            "remaining": max(0, token_budget - used),
            "tokenizer": tokenizer_name(),
        },
        "filters": {
            "fresh_days": fresh_days,
            "start_date": start.isoformat() if start else None,
            "end_date": end.isoformat() if end else None,
            "include_domains": include_domains or [],
            "exclude_domains": exclude_domains or [],
        },
        "search": {
            "engine": meta.get("engine"),
            "engine_requested": meta.get("engine_requested", engine),
            "status": meta.get("status"),
            "cached": bool(meta.get("cached")),
            "results": len(raw),
            "matched_filters": len(kept),
            "undated": undated,
        },
        "warnings": warnings,
        "latency_ms": latency_ms,
    }
