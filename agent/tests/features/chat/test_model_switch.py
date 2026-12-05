"""Switching mid-chat."""

import json

from sillytherin_agent.agent.history import to_langchain
from sillytherin_agent.features.llm_provider.constants import NO_MODEL_REPLY
from tests.fakes.app import events_until, open_tab, posts, reply_to, send_with

OPENROUTER_PICK = "anthropic/claude-sonnet-4.5"


def chat_on_openrouter(app, tab, with_openai_key: bool = True) -> str:
    """Open a chat with one finished exchange (q1, then the fake's "pong") on an OpenRouter model; returns its id."""
    app.save_keys("openrouter", *(["openai"] if with_openai_key else []))
    chat_id = tab.receive_json()["chat_id"]
    reply_to(tab, "q1", OPENROUTER_PICK)
    return chat_id


# Shared setup, to be built as fixtures: a chat with 2 messages on an OpenRouter model


def test_a_new_model_writes_a_line_under_the_last_message(provider_app) -> None:
    with open_tab(provider_app.client) as tab:
        chat_id = chat_on_openrouter(provider_app, tab)
        events = reply_to(tab, "q2", "openai:gpt-a")
        history = provider_app.sessions.resume(chat_id).state.get("history")

    types = [event["type"] for event in events]
    assert types.index("model.switched") < types.index("reply.started")
    assert (
        next(e for e in events if e["type"] == "model.switched")["text"]
        == "Switched to gpt-a (OpenAI API)"
    )
    assert [entry["role"] for entry in history] == [
        "system",
        "user",
        "assistant",
        "notice",
        "user",
        "assistant",
    ]


def test_the_line_survives_reopening_the_chat(provider_app) -> None:
    with open_tab(provider_app.client) as tab:
        chat_id = chat_on_openrouter(provider_app, tab)
        reply_to(tab, "q2", "openai:gpt-a")
    with open_tab(provider_app.client, chat_id) as again:
        ready = again.receive_json()

    assert [(line["role"], line["text"]) for line in ready["messages"]][2] == (
        "notice",
        "Switched to gpt-a (OpenAI API)",
    )


def test_earlier_messages_are_untouched_and_sent_to_the_new_provider(
    provider_app,
) -> None:
    with open_tab(provider_app.client) as tab:
        chat_on_openrouter(provider_app, tab)
        reply_to(tab, "q2", "openai:gpt-a")

    sent = [
        message["content"]
        for message in json.loads(posts(provider_app.openai)[0].body)["messages"]
    ]
    assert "q1" in sent and "pong" in sent and "q2" in sent
    assert not any("Switched to" in text for text in sent)


def test_the_same_model_writes_no_line(provider_app) -> None:
    with open_tab(provider_app.client) as tab:
        chat_id = chat_on_openrouter(provider_app, tab)
        events = reply_to(tab, "q2", OPENROUTER_PICK)
        history = provider_app.sessions.resume(chat_id).state.get("history")

    assert "model.switched" not in [event["type"] for event in events]
    assert [entry["role"] for entry in history] == [
        "system",
        "user",
        "assistant",
        "user",
        "assistant",
    ]


def test_a_new_chat_has_no_line_for_its_first_message(provider_app) -> None:
    provider_app.save_keys("openrouter", "openai")
    with open_tab(provider_app.client) as tab:
        tab.receive_json()
        events = reply_to(tab, "q1", "openai:gpt-a")

    assert "model.switched" not in [event["type"] for event in events]


def test_a_lost_key_writes_no_line_and_the_send_is_refused(provider_app) -> None:
    with open_tab(provider_app.client) as tab:
        chat_id = chat_on_openrouter(provider_app, tab, with_openai_key=False)
        events = reply_to(tab, "q2", "openai:gpt-a")
        history = provider_app.sessions.resume(chat_id).state.get("history")

    assert "model.switched" not in [event["type"] for event in events]
    assert events[-1]["text"] == NO_MODEL_REPLY
    assert [entry["role"] for entry in history] == ["system", "user", "assistant"]


def test_a_notice_is_never_sent_to_any_model() -> None:
    history = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "q"},
        {"role": "notice", "content": "Switched to x (y)"},
        {"role": "assistant", "content": "a"},
    ]

    assert [message.text for message in to_langchain(history)] == ["s", "q", "a"]


def test_a_pick_during_a_reply_does_not_change_that_reply(provider_app) -> None:
    with open_tab(provider_app.client) as tab:
        chat_on_openrouter(provider_app, tab)
        provider_app.openai.hang_seconds = 0.8
        send_with(tab, "q2", "openai:gpt-a")
        send_with(tab, "q3", OPENROUTER_PICK)
        busy = events_until(tab, "error")[-1]
        reply = events_until(tab, "reply.ended")[-1]

    assert busy["code"] == "BUSY"
    assert reply["text"] == "pong"
    assert len(posts(provider_app.openai)) >= 1
