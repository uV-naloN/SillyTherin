"""DuckDuckGo through ddgs: no key; one retry on a failure."""

import asyncio

from ddgs import DDGS
from ddgs.exceptions import DDGSException

from sillytherin_agent.features.web.schemas import SearchHit


def _search(query: str, limit: int, timeout_seconds: float) -> list[SearchHit]:
    """Search the web. "auto" lets ddgs fall back across engines."""
    try:
        results = DDGS(timeout=timeout_seconds).text(
            query, max_results=limit, backend="auto"
        )
    except DDGSException:
        # Free search engines fail now and then; one retry fixes most of it
        results = DDGS(timeout=timeout_seconds).text(
            query, max_results=limit, backend="auto"
        )
    return [
        {"title": hit.get("title"), "url": hit.get("href"), "snippet": hit.get("body")}
        for hit in results
    ]


async def search_duckduckgo(
    query: str, limit: int, timeout_seconds: float
) -> list[SearchHit]:
    """The hits; ddgs is blocking, so it runs in a thread."""
    return await asyncio.to_thread(_search, query, limit, timeout_seconds)
