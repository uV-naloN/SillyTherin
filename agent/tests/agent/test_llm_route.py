"""The client follows the picked model."""

import asyncio

import pytest

from sillytherin_agent.agent.client import APP_TITLE, build_connection_model
from sillytherin_agent.agent.models import LlmConnection, ModelRequest
from sillytherin_agent.features.llm_provider.constants import NO_MODEL_REPLY
from tests.conftest import FAKE_OPENAI_KEY, FAKE_OPENROUTER_KEY, override_config
from tests.fakes.app import open_tab, posts, reply_to
from tests.fakes.network import FakeOpenAI, FakeOpenRouter, fake_openai, fake_openrouter

# Shared setup: both fakes, both keys
OPENROUTER_MODEL = "anthropic/claude-sonnet-4.5"


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch):
    with fake_openrouter() as openrouter, fake_openai(models=["gpt-a"]) as openai:
        override_config(monkeypatch, openrouter_url=openrouter.base_url)
        yield openrouter, openai


def openrouter_connection(fake: FakeOpenRouter) -> LlmConnection:
    return LlmConnection(
        "openrouter", fake.base_url, FAKE_OPENROUTER_KEY, OPENROUTER_MODEL
    )


def openai_connection(fake: FakeOpenAI) -> LlmConnection:
    return LlmConnection("openai-compatible", fake.base_url, FAKE_OPENAI_KEY, "gpt-a")


def reply_chunks(connection: LlmConnection) -> list[str]:
    async def collect() -> list[str]:
        model = build_connection_model(
            ModelRequest(connection.model, [], {}, connection), connection
        )
        return [
            chunk.text
            for chunk in [c async for c in model.astream("hello")]
            if chunk.text
        ]

    return asyncio.run(collect())


def test_openrouter_still_uses_its_address_key_and_title(fakes) -> None:
    openrouter, openai = fakes

    reply_chunks(openrouter_connection(openrouter))

    [request] = openrouter.requests
    assert (request.method, request.path) == ("POST", "/api/v1/chat/completions")
    assert request.headers["x-title"] == APP_TITLE
    assert "http-referer" not in request.headers
    assert request.headers["authorization"] == f"Bearer {FAKE_OPENROUTER_KEY}"
    assert openai.requests == []


def test_openai_model_uses_the_openai_address_and_key(fakes) -> None:
    openrouter, openai = fakes

    reply_chunks(openai_connection(openai))

    [request] = openai.requests
    assert (request.method, request.path) == ("POST", "/v1/chat/completions")
    assert request.headers["authorization"] == f"Bearer {FAKE_OPENAI_KEY}"
    assert openrouter.requests == []


def test_openai_reply_streams_in_chunks(fakes) -> None:
    _openrouter, openai = fakes

    assert "".join(reply_chunks(openai_connection(openai))) == "pong"


def test_picking_an_openrouter_model_again_goes_back_to_openrouter(fakes) -> None:
    openrouter, openai = fakes

    reply_chunks(openai_connection(openai))
    reply_chunks(openrouter_connection(openrouter))

    assert len(openai.requests) == 1
    [request] = openrouter.requests
    assert request.headers["authorization"] == f"Bearer {FAKE_OPENROUTER_KEY}"


def test_the_openrouter_key_is_never_sent_to_openai(provider_app) -> None:
    provider_app.save_keys("openrouter")
    with open_tab(provider_app.client) as tab:
        tab.receive_json()
        reply = reply_to(tab, "hi", "openai:gpt-a")[-1]

    assert reply["text"] == NO_MODEL_REPLY
    assert provider_app.openai.requests == []


def test_the_openai_key_is_never_sent_to_openrouter(provider_app) -> None:
    provider_app.save_keys("openai")
    with open_tab(provider_app.client) as tab:
        tab.receive_json()
        reply = reply_to(tab, "hi", "anthropic/claude-sonnet-4.5")[-1]

    assert (
        reply["text"] == NO_MODEL_REPLY
    )  # without its key OpenRouter offers nothing, so nothing is sent there
    assert provider_app.openrouter.requests == []


def test_a_model_not_offered_is_refused(provider_app) -> None:
    provider_app.save_keys("openrouter", "openai")
    with open_tab(provider_app.client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        reply = reply_to(tab, "hi", "openai:not-listed")[-1]
        history = provider_app.sessions.resume(chat_id).state.get("history")

    assert reply["text"] == NO_MODEL_REPLY
    assert posts(provider_app.openai) == [] and posts(provider_app.openrouter) == []
    assert [entry["role"] for entry in history] == ["system"]
