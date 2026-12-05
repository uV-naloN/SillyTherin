"""The app operation the web_search tool needs during one chat turn."""

from typing import Protocol

from sillytherin_agent.features.web.models import SearchHit


class SearchAccess(Protocol):
    async def search(self, query: str) -> tuple[list[SearchHit], str | None]: ...
