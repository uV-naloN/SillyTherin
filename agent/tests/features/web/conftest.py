"""Shared setup for the web search tests: a fresh database, fake keys, and vendor answers faked with httpx.MockTransport."""

import asyncio
import json

import httpx
import pytest

from sillytherin_agent.db import engine as db
from sillytherin_agent.features.app_settings.repository import SqlAppSettings
from sillytherin_agent.features.app_settings.service import AppSettings
from sillytherin_agent.features.provider_keys.repository import SqlProviderKeys
from sillytherin_agent.features.provider_keys.service import ProviderKeyService
from sillytherin_agent.features.web.service import SearchService

EXA_KEY = "fake-exa-a1b2"
SERPAPI_KEY = "fake-serpapi-c3d4"
NOW = "2026-01-01T00:00:00Z"
DUCKDUCKGO_HIT = {
    "title": "DDG",
    "url": "https://ddg.example/a",
    "snippet": "from ddgs",
}


def exa_body(count: int = 2, *, text: str | None = "A snippet from Exa") -> dict:
    return {
        "results": [
            {"title": f"Exa {n}", "url": f"https://exa.example/{n}", "text": text}
            for n in range(count)
        ]
    }


def serpapi_body(count: int = 2) -> dict:
    return {
        "organic_results": [
            {
                "title": f"Serp {n}",
                "link": f"https://serp.example/{n}",
                "snippet": "A snippet",
            }
            for n in range(count)
        ]
    }


class FakeVendors:
    """Answers the Exa and SerpApi requests; every request is kept so tests can look at it."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.exa: httpx.Response | Exception = httpx.Response(200, json=exa_body())
        self.serpapi: httpx.Response | Exception = httpx.Response(
            200, json=serpapi_body()
        )

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.exa if request.url.host == "api.exa.ai" else self.serpapi
        if isinstance(answer, Exception):
            raise answer
        return answer

    def client(self, timeout: float = 10) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(self.handle), timeout=timeout
        )

    def sent_json(self) -> dict:
        return json.loads(self.requests[-1].content)


class FakeDuckDuckGo:
    """Stands in for the ddgs client; counts its calls."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    async def __call__(
        self, query: str, limit: int, timeout_seconds: float
    ) -> list[dict]:
        self.calls.append((query, limit))
        return [DUCKDUCKGO_HIT]


@pytest.fixture
def root(tmp_path):
    workspace_root = tmp_path / "workspaces"
    yield workspace_root
    db.close_database(workspace_root)


@pytest.fixture
def settings(root) -> AppSettings:
    return AppSettings(SqlAppSettings(root))


@pytest.fixture
def keys(root) -> ProviderKeyService:
    return ProviderKeyService(SqlProviderKeys(root, lambda: NOW))


@pytest.fixture
def vendors() -> FakeVendors:
    return FakeVendors()


@pytest.fixture
def duckduckgo() -> FakeDuckDuckGo:
    return FakeDuckDuckGo()


@pytest.fixture
def search(settings, keys, vendors, duckduckgo) -> SearchService:
    return SearchService(
        settings,
        keys,
        lambda: 5,
        http_factory=lambda timeout: vendors.client(timeout),
        duckduckgo=duckduckgo,
    )


def save_key(keys: ProviderKeyService, provider: str, key: str) -> None:
    asyncio.run(keys.save(provider, key))
