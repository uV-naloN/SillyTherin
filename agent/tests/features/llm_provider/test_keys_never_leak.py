"""Keys never leak."""

import json
import logging

import pytest
from starlette.websockets import WebSocketDisconnect

from tests.conftest import FAKE_OPENAI_KEY, FAKE_OPENROUTER_KEY
from tests.fakes.app import OWN_HOST, events_until, open_tab, posts, reply_to, send_with

# Shared setup, to be built as fixtures: both keys saved, OpenAI model picked, caplog at DEBUG


def test_no_key_in_any_log_line_even_at_debug(
    provider_app, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    provider_app.save_keys("openrouter", "openai")
    with open_tab(provider_app.client) as tab:
        tab.receive_json()
        reply_to(tab, "q1", "openai:gpt-a")  # a reply and a list fetch
        provider_app.openai.status = 401
        reply_to(tab, "q2", "openai:gpt-a")  # a failed reply

    assert FAKE_OPENAI_KEY not in caplog.text


def test_error_texts_never_contain_a_key(provider_app) -> None:
    provider_app.save_keys("openrouter", "openai")
    with open_tab(provider_app.client) as tab:
        tab.receive_json()
        reply_to(tab, "q1", "openai:gpt-a")
        provider_app.openai.status = 401  # the fake quotes the key in its error body
        frames = reply_to(tab, "q2", "openai:gpt-a")

    assert FAKE_OPENAI_KEY not in json.dumps(frames)


def test_no_key_in_a_trace_or_page_event(provider_app) -> None:
    provider_app.save_keys("openrouter", "openai")
    with open_tab(provider_app.client) as tab:
        frames = [tab.receive_json()]
        frames += reply_to(tab, "q1", "openai:gpt-a")
        tab.send_json(
            {
                "type": "panel.action",
                "request_id": "r1",
                "name": "pk_list",
                "payload": {},
            }
        )
        frames += events_until(tab, "panel.result")

    assert FAKE_OPENAI_KEY not in json.dumps(
        frames
    ) and FAKE_OPENROUTER_KEY not in json.dumps(frames)


def test_foreign_origin_cannot_send_to_the_socket(provider_app) -> None:
    provider_app.save_keys("openrouter", "openai")
    foreign = {"origin": "http://evil.example", "host": OWN_HOST}
    with (
        pytest.raises(WebSocketDisconnect),
        provider_app.client.websocket_connect("/ws/chat", headers=foreign) as tab,
    ):
        send_with(tab, "hi", "openai:gpt-a")
        tab.receive_json()

    assert posts(provider_app.openai) == []


def test_only_the_configured_addresses_are_called(provider_app) -> None:
    provider_app.save_keys("openrouter", "openai")
    with open_tab(provider_app.client) as tab:
        tab.receive_json()
        reply_to(tab, "q1", "openai:gpt-a")
        reply_to(tab, "q2", "anthropic/claude-sonnet-4.5")

    assert {request.path for request in provider_app.openai.requests} <= {
        "/v1/models",
        "/v1/chat/completions",
    }
    assert {request.path for request in provider_app.openrouter.requests} <= {
        "/api/v1/models",
        "/api/v1/chat/completions",
    }
