"""Titles."""

import asyncio
import time
from functools import partial

from sillytherin_agent.features.chat_history.clients import OpenRouterTitleWriter
from tests.fakes.app import open_tab, posts, reply_to

# Shared setup, to be built as fixtures: OpenAI model picked, key saved


def test_the_title_is_written_by_the_picked_models_provider(provider_app) -> None:
    provider_app.save_keys("openrouter", "openai")
    with open_tab(provider_app.client) as tab:
        tab.receive_json()
        reply_to(tab, "First question", "openai:gpt-a")
        deadline = time.monotonic() + 5
        while len(posts(provider_app.openai)) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)

    assert len(posts(provider_app.openai)) == 2  # the reply and the title
    assert posts(provider_app.openrouter) == []


def test_no_key_means_no_title_and_no_request(provider_app) -> None:
    writer = OpenRouterTitleWriter(
        partial(provider_app.keys.key_for, "openrouter"),
        provider_app.llm.connection_for,
    )

    assert asyncio.run(writer.summarise("First question", "openai:gpt-a")) == ""
    assert provider_app.openai.requests == []
