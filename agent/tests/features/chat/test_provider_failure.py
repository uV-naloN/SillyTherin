"""A provider failure stops at once."""

import json

from sillytherin_agent.features.provider_keys.exceptions import (
    describe_provider_failure,
)
from tests.conftest import FAKE_OPENAI_KEY
from tests.fakes.app import open_tab, posts, reply_to


def failing_reply(app, status: int) -> tuple[dict, str]:
    """One exchange on an OpenRouter model, then a message to an OpenAI model whose provider answers `status`.

    Returns that message's reply and the chat id; every frame seen is kept in `app.frames`."""
    app.save_keys("openrouter", "openai")
    with open_tab(app.client) as tab:
        ready = tab.receive_json()
        app.frames = [ready]
        app.frames += reply_to(tab, "q1", "anthropic/claude-sonnet-4.5")
        app.openai.status = status
        events = reply_to(tab, "q2", "openai:gpt-a")
        app.frames += events
    return events[-1], ready["chat_id"]


# Shared setup, to be built as fixtures: OpenAI model picked, fake_openai answers an error


def test_401_says_check_the_key(provider_app) -> None:
    reply, _chat_id = failing_reply(provider_app, 401)

    assert "OpenAI" in reply["text"] and "Settings → Providers" in reply["text"]
    assert len(posts(provider_app.openai)) == 1


def test_429_says_quota_or_billing(provider_app) -> None:
    reply, _chat_id = failing_reply(provider_app, 429)

    assert (
        "limit is used up" in reply["text"]
        and "plan or billing" in reply["text"]
        and "send your message again" in reply["text"]
    )


def test_5xx_or_timeout_says_try_again_later(provider_app) -> None:
    reply, _chat_id = failing_reply(provider_app, 500)

    assert "can't be reached" in reply["text"] and "Try again" in reply["text"]
    assert (
        describe_provider_failure("OpenAI API", None) == reply["text"]
    )  # a timeout reads the same


def test_no_retry_after_an_error(provider_app) -> None:
    failing_reply(provider_app, 500)

    assert len(posts(provider_app.openai)) == 1


def test_the_key_is_not_in_the_text(provider_app) -> None:
    reply, _chat_id = failing_reply(provider_app, 401)

    assert FAKE_OPENAI_KEY not in json.dumps(reply)
    assert FAKE_OPENAI_KEY not in json.dumps(provider_app.frames)


def test_history_has_no_half_turn(provider_app) -> None:
    _reply, chat_id = failing_reply(provider_app, 500)

    history = provider_app.sessions.resume(chat_id).state.get("history")
    assert [entry["role"] for entry in history] == [
        "system",
        "user",
        "assistant",
        "notice",
        "user",
        "assistant",
    ]
    assert not any(
        entry.get("tool_calls") or entry["role"] == "tool" for entry in history
    )
