"""Nothing picked yet."""

from sillytherin_agent.features.llm_provider.constants import NO_MODEL_REPLY
from tests.fakes.app import open_tab, posts, reply_to


def refused_text(app, model: str) -> str:
    app.save_keys("openrouter", "openai")
    with open_tab(app.client) as tab:
        tab.receive_json()
        return reply_to(tab, "hi", model)[-1]["text"]


# Shared setup, to be built as fixtures: fresh database, no OPENROUTER_MODEL, both providers usable, a chat open


def test_a_send_without_a_model_asks_to_choose(provider_app) -> None:
    provider_app.save_keys("openrouter", "openai")
    with open_tab(provider_app.client) as tab:
        tab.receive_json()
        reply = reply_to(tab, "hi", "")[-1]

    assert reply["text"] == NO_MODEL_REPLY
    assert posts(provider_app.openai) == [] and posts(provider_app.openrouter) == []
    assert provider_app.saved.list_chat_groups() == []


def test_an_unoffered_id_is_refused(provider_app) -> None:
    assert refused_text(provider_app, "x/not-listed") == NO_MODEL_REPLY
    assert posts(provider_app.openai) == [] and posts(provider_app.openrouter) == []


def test_a_garbage_id_is_refused(provider_app) -> None:
    assert refused_text(provider_app, "::") == NO_MODEL_REPLY
    assert posts(provider_app.openai) == [] and posts(provider_app.openrouter) == []


def test_a_refused_send_starts_no_title_and_adds_no_message(provider_app) -> None:
    provider_app.save_keys("openrouter", "openai")
    with open_tab(provider_app.client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        reply_to(tab, "hi", "")
        history = provider_app.sessions.resume(chat_id).state.get("history")

    assert [entry["role"] for entry in history] == ["system"]
    assert provider_app.saved.list_chat_groups() == []
    assert posts(provider_app.openai) == [] and posts(provider_app.openrouter) == []
