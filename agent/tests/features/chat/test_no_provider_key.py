"""Group 7 — start and reply without a key (AC10). The app-start check is in tests/test_config.py."""

import asyncio
from functools import partial

import pytest

from sillytherin_agent.features.chat_history import clients
from sillytherin_agent.features.chat_history.clients import OpenRouterTitleWriter
from sillytherin_agent.features.provider_keys.constants import NO_KEY_REPLY
from tests.fakes.app import events_until, open_tab, send_message, text_chunk

# Baseline: no .env key and nothing saved


@pytest.fixture(autouse=True)
def no_saved_key(services) -> None:
    """The shared app fixture saves a key so replies work; these tests start without one."""
    asyncio.run(services.actions.provider_keys.remove("openrouter"))


def test_the_model_picker_still_lists_models(client) -> None:
    # Changed: (edge) open a chat
    # Then: the catalog needs no key
    with open_tab(client) as tab:
        ready = tab.receive_json()

    models = next(picker for picker in ready["pickers"] if picker["id"] == "model")
    assert models["options"]


def test_after_saving_a_key_the_next_message_gets_a_reply(
    client, model, keys_sent
) -> None:
    # Changed: (✅) save a key, then send
    # Then: a reply, without restarting
    model.scripts.append([text_chunk("Hello")])
    with open_tab(client) as tab:
        tab.receive_json()
        send_message(tab)
        assert events_until(tab, "reply.ended")[-1]["text"] == NO_KEY_REPLY
        tab.send_json(
            {
                "type": "panel.action",
                "request_id": "r1",
                "name": "pk_save",
                "payload": {
                    "provider": "openrouter",
                    "key": "pasted-openrouter-key-3333",
                },
            }
        )
        events_until(tab, "panel.result")
        send_message(tab)
        events = events_until(tab, "reply.ended")

    assert events[-1]["text"] == "Hello"
    assert keys_sent == ["pasted-openrouter-key-3333"]


def test_a_message_without_a_key_says_where_to_add_it_and_calls_no_model(
    client, model, keys_sent
) -> None:
    # Changed: ❌1 send a message
    # Then: the reply is the add-a-key text; the fake model got no call
    with open_tab(client) as tab:
        tab.receive_json()
        send_message(tab)
        events = events_until(tab, "reply.ended")

    assert (
        NO_KEY_REPLY
        == "Add your OpenRouter key in Settings → Providers to get replies."
    )
    assert events[-1]["text"] == NO_KEY_REPLY
    assert keys_sent == []


def test_no_title_is_requested_without_a_key(services, monkeypatch) -> None:
    # Changed: ❌2 the first message of a chat
    # Then: the title writer asks for nothing: no model is built, the chat keeps its default title
    def never(*_arguments, **_keywords):
        raise AssertionError("a model was built without a key")

    monkeypatch.setattr(clients, "build_chat_model", never)
    writer = OpenRouterTitleWriter(
        partial(services.actions.provider_keys.key_for, "openrouter")
    )

    assert asyncio.run(writer.summarise("hello", "some/model")) == ""
