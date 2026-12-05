"""Browser payloads for choosing the web search provider, and the shape of one search hit."""

from typing import Annotated, Literal, TypedDict

from pydantic import Field

from sillytherin_agent.shared.wire import PageEvent

PROVIDER_ID_MAX = 32


class SetSearchProviderPayload(PageEvent):
    """`ws_set`: which engine the assistant searches with, for every chat."""

    provider: Annotated[
        str, Field(min_length=1, max_length=PROVIDER_ID_MAX)
    ]  # duckduckgo, exa or serpapi


class SearchProviderChosen(TypedDict):
    provider: str


class SearchProviderSaved(TypedDict):
    state: Literal["saved"]
    provider: str


class SearchProviderError(TypedDict):
    code: str  # BAD_PAYLOAD or WRITE_FAILED
    message: str


class SearchProviderRejected(TypedDict):
    state: Literal["error"]
    error: SearchProviderError


SearchProviderResult = (
    SearchProviderChosen | SearchProviderSaved | SearchProviderRejected
)


class SearchHit(TypedDict):
    """One result as `web_search` hands it to the model."""

    title: str | None
    url: str | None
    snippet: str | None
