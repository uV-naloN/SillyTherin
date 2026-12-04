"""Nothing internal reaches the page: no tracebacks, no API key."""

import asyncio
import json

from sillytherin_agent import config
from sillytherin_agent.api import dispatch as chat_socket
from sillytherin_agent.api.frames import ChatStop
from sillytherin_agent.features.web.tools import web_search
from tests.conftest import override_config
from tests.fakes.app import (
    events_until,
    open_tab,
    send_message,
    text_chunk,
    tool_call_chunk,
)

# ---- No leaks · API
# Baseline: Given a full turn with a tool step, Settings and a toast · When every event sent to the page is collected


def test_handler_crash_sends_a_generic_error(client, monkeypatch):
    # Changed: a handler raises
    # Then: error "Something went wrong; see the app log." with no traceback or file path
    # Demonstrates: failures don't expose the app's insides
    async def crash(_chat, _event) -> None:
        raise RuntimeError("secret detail in /home/user/project/file.py")

    monkeypatch.setitem(chat_socket.EVENT_HANDLERS, ChatStop, crash)
    with open_tab(client) as tab:
        tab.receive_json()
        tab.send_json({"type": "chat.stop"})
        error = tab.receive_json()

    assert error == {
        "type": "error",
        "code": "INTERNAL",
        "message": "Something went wrong; see the app log.",
    }


def test_no_event_carries_the_api_key(client, model, monkeypatch):
    # Changed: nothing
    # Then: the OpenRouter key appears in no event
    # Demonstrates: the key never leaves the server
    key = config.settings().openrouter_api_key or "sk-or-placeholder-for-the-test"
    override_config(monkeypatch, openrouter_api_key=key)

    async def found(query: str, runtime: object) -> tuple[str, str]:
        return "results", "3 results"

    monkeypatch.setattr(web_search.web_search, "coroutine", found)
    model.scripts += [
        [tool_call_chunk("web_search", {"query": "q"})],
        [text_chunk("Done")],
    ]
    with open_tab(client) as tab:
        events = [tab.receive_json()]
        tab.send_json({"type": "settings.update", "values": {"show_thinking": False}})
        send_message(tab)
        events += events_until(tab, "reply.ended")
        tab.send_json({"type": "nope"})
        events.append(tab.receive_json())

    sent = json.dumps(events)
    assert key not in sent


def test_s1_no_event_sent_to_the_page_carries_a_saved_key(
    client, services, model
) -> None:
    # Baseline: a fake key saved for every provider · Changed: nothing
    # Then: session.ready, Settings, panel results, toasts and errors never contain the key (AC3, AC8)
    secrets = [
        f"SECRET-KEY-{provider}-a1b2"
        for provider in ("openrouter", "openai", "groq", "exa", "serpapi")
    ]
    for provider, secret in zip(
        ("openrouter", "openai", "groq", "exa", "serpapi"), secrets, strict=True
    ):
        asyncio.run(services.actions.provider_keys.save(provider, secret))
    with open_tab(client) as tab:
        events = [tab.receive_json()]
        tab.send_json({"type": "settings.update", "values": {"show_thinking": False}})
        for name, payload in (
            ("pk_list", {}),
            ("pk_save", {"provider": "exa", "key": "SECRET-KEY-new-c3d4"}),
            ("pk_remove", {"provider": "exa"}),
        ):
            tab.send_json(
                {
                    "type": "panel.action",
                    "request_id": "r1",
                    "name": name,
                    "payload": payload,
                }
            )
            events += events_until(tab, "panel.result")
        send_message(tab)
        events += events_until(tab, "reply.ended")
        tab.send_json({"type": "nope"})
        events.append(tab.receive_json())

    sent = json.dumps(events)
    assert not [
        secret for secret in [*secrets, "SECRET-KEY-new-c3d4"] if secret in sent
    ]
