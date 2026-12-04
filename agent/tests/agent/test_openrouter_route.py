"""The chat client and model picker use the configured OpenRouter address."""

import asyncio

import pytest

from sillytherin_agent.agent import catalog as llm
from sillytherin_agent.agent.client import APP_TITLE, build_chat_model
from sillytherin_agent.agent.models import ModelRequest
from tests.conftest import FAKE_OPENROUTER_KEY, override_config
from tests.fakes.agent import THINKS_AND_TOOLS
from tests.fakes.network import fake_openrouter

SYNTHETIC_KEY = "synthetic-test-key"


def test_chat_model_calls_configured_openrouter_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with fake_openrouter() as openrouter:
        override_config(monkeypatch, openrouter_url=openrouter.base_url)
        override_config(monkeypatch, openrouter_api_key=SYNTHETIC_KEY)
        chat_model = build_chat_model(
            ModelRequest(THINKS_AND_TOOLS, [], {}), FAKE_OPENROUTER_KEY
        )

        async def collect_reply() -> None:
            async for _chunk in chat_model.astream("hello"):
                pass

        asyncio.run(collect_reply())

    [request] = openrouter.requests
    assert (request.method, request.path) == ("POST", "/api/v1/chat/completions")
    assert request.headers["x-title"] == APP_TITLE
    assert "http-referer" not in request.headers


def test_catalog_fetches_models_from_configured_openrouter_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    models = [
        {"id": "x/y", "name": "X: Y", "architecture": {"output_modalities": ["text"]}}
    ]
    monkeypatch.setattr(llm, "_catalog", None)
    with fake_openrouter(models=models) as openrouter:
        override_config(monkeypatch, openrouter_url=openrouter.base_url)
        catalog = asyncio.run(llm.model_catalog())

    assert list(catalog) == ["x/y"]
    assert [request.path for request in openrouter.requests] == ["/api/v1/models"]
