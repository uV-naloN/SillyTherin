"""Exa search: one POST to the fixed Exa address with the saved key in a header."""

import httpx

from sillytherin_agent.features.web.constants import EXA_URL, SNIPPET_MAX_CHARS
from sillytherin_agent.features.web.exceptions import (
    SearchProblem,
    failure_message,
    unreadable_message,
)
from sillytherin_agent.features.web.schemas import SearchHit

PROVIDER = "exa"


async def search_exa(
    http: httpx.AsyncClient, key: str, query: str, limit: int
) -> list[SearchHit]:
    """The hits, or a SearchProblem that names Exa; no error text ever carries the key."""
    body = {
        "query": query,
        "numResults": limit,
        "contents": {"text": {"maxCharacters": SNIPPET_MAX_CHARS}},
    }
    try:
        response = await http.post(EXA_URL, headers={"x-api-key": key}, json=body)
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
        results = response.json()["results"]
        return [
            {
                "title": hit.get("title"),
                "url": hit.get("url"),
                "snippet": (hit.get("text") or "")[:SNIPPET_MAX_CHARS],
            }
            for hit in results[:limit]
        ]
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
