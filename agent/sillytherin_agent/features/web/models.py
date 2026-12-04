"""The shape of one search hit."""

from typing import TypedDict


class SearchHit(TypedDict):
    """One result as `web_search` hands it to the model."""

    title: str | None
    url: str | None
    snippet: str | None
