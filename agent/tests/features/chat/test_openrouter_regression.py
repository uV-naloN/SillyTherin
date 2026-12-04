"""Only an OpenRouter key set up: nothing changes."""

import asyncio

from sillytherin_agent.config import read_providers
from sillytherin_agent.features.llm_provider.service import LlmProviderService
from tests.conftest import FAKE_OPENROUTER_KEY
from tests.fakes.app import model_picker, open_tab, posts, reply_to

# Shared setup, to be built as fixtures: only the OpenRouter key (imported from .env), no OPENROUTER_MODEL


def test_only_the_env_openrouter_key_still_replies(provider_app) -> None:
    provider_app.keys.import_env_key_once(
        FAKE_OPENROUTER_KEY
    )  # the one-time import of the key from .env
    with open_tab(provider_app.client) as tab:
        tab.receive_json()
        reply = reply_to(tab, "hi", "anthropic/claude-sonnet-4.5")[-1]

    assert reply["text"] == "pong"
    assert posts(provider_app.openrouter) and provider_app.openai.requests == []


def test_the_openrouter_list_is_unchanged(provider_app) -> None:
    provider_app.save_keys("openrouter")
    with open_tab(provider_app.client) as tab:
        ready = tab.receive_json()

    options = model_picker(ready)["options"]
    assert [(option["id"], option["name"], option["group"]) for option in options] == [
        ("anthropic/claude-sonnet-4.5", "Claude Sonnet 4.5", "OpenRouter"),
        ("google/gemma-4-31b-it", "Gemma 4 31B", "OpenRouter"),
    ]


def test_config_without_a_providers_section_still_loads(world) -> None:
    assert read_providers({}) == {}
    world.save_keys("openrouter")
    only_openrouter = LlmProviderService(world.keys, dict, world.service._picks)

    assert [group.label for group in asyncio.run(only_openrouter.catalog())] == [
        "OpenRouter"
    ]
