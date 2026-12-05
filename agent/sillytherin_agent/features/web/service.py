"""The chosen web search provider, and the one search the assistant runs with it."""

from collections.abc import Awaitable, Callable

import httpx

from sillytherin_agent.features.app_settings.exceptions import SettingsWriteFailed
from sillytherin_agent.features.app_settings.service import AppSettings
from sillytherin_agent.features.provider_keys.service import ProviderKeyService
from sillytherin_agent.features.web.clients.duckduckgo import search_duckduckgo
from sillytherin_agent.features.web.clients.exa import search_exa
from sillytherin_agent.features.web.clients.serpapi import search_serpapi
from sillytherin_agent.features.web.constants import (
    DEFAULT_SEARCH_PROVIDER,
    SEARCH_PROVIDER_IDS,
    SETTING_NAME,
)
from sillytherin_agent.features.web.exceptions import SearchProblem, missing_key_note
from sillytherin_agent.features.web.schemas import SearchHit

DEFAULT_TIMEOUT_SECONDS = 10.0
KEYED_CLIENTS = {"exa": search_exa, "serpapi": search_serpapi}
DuckDuckGo = Callable[[str, int, float], Awaitable[list[SearchHit]]]


def check_search_provider(provider: str) -> str:
    """The provider id when it is one of the three; otherwise a BAD_PAYLOAD problem."""
    if provider not in SEARCH_PROVIDER_IDS:
        raise SearchProblem("Unknown provider.", "BAD_PAYLOAD")
    return provider


class SearchService:
    """Calls exactly one provider per search; falls back to DuckDuckGo only when the chosen key is missing."""

    def __init__(
        self,
        settings: AppSettings,
        keys: ProviderKeyService,
        limit: Callable[[], int],
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        http_factory: Callable[..., httpx.AsyncClient] = httpx.AsyncClient,
        duckduckgo: DuckDuckGo = search_duckduckgo,
    ) -> None:
        self._settings = settings
        self._keys = keys
        self._limit = limit  # results per search, from config
        self._timeout = timeout_seconds
        self._http_factory = (
            http_factory  # called with timeout=...; tests hand in a fake transport
        )
        self._duckduckgo = duckduckgo

    def chosen(self) -> str:
        """The chosen provider; DuckDuckGo when nothing was chosen or the stored value is unknown."""
        stored = self._settings.get(SETTING_NAME)
        return stored if stored in SEARCH_PROVIDER_IDS else DEFAULT_SEARCH_PROVIDER

    def choose(self, provider: str) -> str:
        """Save the choice; the key is not needed to choose."""
        check_search_provider(provider)
        try:
            self._settings.put(SETTING_NAME, provider)
        except SettingsWriteFailed as failure:
            raise SearchProblem(failure.message, "WRITE_FAILED") from None
        return provider

    async def search(self, query: str) -> tuple[list[SearchHit], str | None]:
        """The hits and an optional note for the step ("Exa key missing, used DuckDuckGo...")."""
        provider = self.chosen()
        limit = self._limit()
        if provider == DEFAULT_SEARCH_PROVIDER:
            return await self._duckduckgo(query, limit, self._timeout), None
        key = (self._keys.key_for(provider) or "").strip()
        if not key:
            return await self._duckduckgo(
                query, limit, self._timeout
            ), missing_key_note(provider)
        async with self._http_factory(timeout=self._timeout) as http:
            hits = await KEYED_CLIENTS[provider](http, key, query, limit)
        return hits[:limit], None
