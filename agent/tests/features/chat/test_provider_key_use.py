"""Group 6 — replies use the saved key (AC5, AC6)."""

import asyncio
from functools import partial

from sillytherin_agent.features.chat_history import clients
from sillytherin_agent.features.chat_history.clients import OpenRouterTitleWriter
from tests.fakes.app import events_until, open_tab, send_message, text_chunk

# Baseline: an OpenRouter key saved in the app
FIRST_KEY = "saved-openrouter-key-1111"
SECOND_KEY = "replaced-openrouter-key-2222"


def save_key(services, key: str) -> None:
    asyncio.run(services.actions.provider_keys.save("openrouter", key))


def reply_to(tab, text: str = "hi") -> None:
    send_message(tab, text)
    events_until(tab, "reply.ended")


def test_a_reply_uses_the_saved_key(client, services, model, keys_sent) -> None:
    # Changed: nothing (✅ baseline)
    # Then: the model is built with the saved key
    save_key(services, FIRST_KEY)
    model.scripts.append([text_chunk("Hello")])
    with open_tab(client) as tab:
        tab.receive_json()
        reply_to(tab)

    assert keys_sent == [FIRST_KEY]


def test_a_chat_title_uses_the_saved_key(services, monkeypatch) -> None:
    # Changed: (✅) the first message of a chat
    # Then: the title request uses the saved key
    save_key(services, FIRST_KEY)
    built_with: list[str | None] = []

    class FakeTitleModel:
        def bind(self, **_options):
            return self

        async def ainvoke(self, _messages):
            return type("Reply", (), {"content": "A short title"})()

    def build(_request, api_key):
        built_with.append(api_key)
        return FakeTitleModel()

    monkeypatch.setattr(clients, "build_chat_model", build)
    writer = OpenRouterTitleWriter(
        partial(services.actions.provider_keys.key_for, "openrouter")
    )

    assert asyncio.run(writer.summarise("hello", "some/model")) == "A short title"
    assert built_with == [FIRST_KEY]


def test_the_next_message_uses_a_key_replaced_in_between(
    client, services, model, keys_sent
) -> None:
    # Changed: (✅) a new key saved between two messages
    # Then: the second message uses the new key (AC5)
    save_key(services, FIRST_KEY)
    model.scripts += [[text_chunk("one")], [text_chunk("two")]]
    with open_tab(client) as tab:
        tab.receive_json()
        reply_to(tab, "first")
        save_key(services, SECOND_KEY)
        reply_to(tab, "second")

    assert keys_sent == [FIRST_KEY, SECOND_KEY]


def test_a_removed_key_is_not_sent_again(client, services, model, keys_sent) -> None:
    # Changed: ❌1 the key is removed
    # Then: no model request carries the old key (AC6)
    save_key(services, FIRST_KEY)
    asyncio.run(services.actions.provider_keys.remove("openrouter"))
    with open_tab(client) as tab:
        tab.receive_json()
        reply_to(tab)

    assert FIRST_KEY not in keys_sent
    assert keys_sent == []
