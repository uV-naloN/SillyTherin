"""SerpApi Google search: one GET to the fixed SerpApi address; the key travels in the address, so no log line may show it."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager

import httpx

from sillytherin_agent.features.web.constants import SERPAPI_URL
from sillytherin_agent.features.web.exceptions import (
    SearchProblem,
    failure_message,
    unreadable_message,
)
from sillytherin_agent.features.web.schemas import SearchHit

PROVIDER = "serpapi"
NO_RESULTS_ERROR = (
    "hasn't returned any results"  # SerpApi's own text for a search with no hits
)
HTTP_LOGGERS = (
    "httpx",
    "httpcore",
)  # they log the full request address, which holds the key


@contextmanager
def quiet_http_logs() -> Iterator[None]:
    """Turn the HTTP libraries' logs down to warnings while a request carries the key in its address."""
    loggers = [logging.getLogger(name) for name in HTTP_LOGGERS]
    levels = [logger.level for logger in loggers]
    for logger in loggers:
        logger.setLevel(logging.WARNING)
    try:
        yield
    finally:
        for logger, level in zip(loggers, levels, strict=True):
            logger.setLevel(level)


async def search_serpapi(
    http: httpx.AsyncClient, key: str, query: str, limit: int
) -> list[SearchHit]:
    """The hits (cut to `limit` here), or a SearchProblem that names SerpApi; no error text ever carries the key or the address."""
    params = {"engine": "google", "q": query, "api_key": key}
    try:
        with quiet_http_logs():
            response = await http.get(SERPAPI_URL, params=params)
    except httpx.HTTPError:
        response = None  # raised below, outside the except block, so the error text never rides along as context
    if response is None:
        raise SearchProblem(failure_message(PROVIDER, None))
    if response.status_code != 200:
        raise SearchProblem(failure_message(PROVIDER, response.status_code))
    hits = _hits(response, limit)
    if hits is None:
        raise SearchProblem(unreadable_message(PROVIDER))
    return hits


def _hits(response: httpx.Response, limit: int) -> list[SearchHit] | None:
    """The hits, or None when the answer isn't a list of results."""
    try:
        body = response.json()
        if "organic_results" not in body and NO_RESULTS_ERROR in str(
            body.get("error", "")
        ):
            return []
        return [
            {
                "title": hit.get("title"),
                "url": hit.get("link"),
                "snippet": hit.get("snippet"),
            }
            for hit in body["organic_results"][:limit]
        ]
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
