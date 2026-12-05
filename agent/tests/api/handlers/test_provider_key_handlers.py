"""Group 5 — the three actions through the real socket (AC1–AC7)."""

import asyncio
import json

import pytest

from sillytherin_agent.api import dispatch
from tests.fakes.app import events_until, model_picker, open_tab

# Baseline: an open tab and no keys
KEY = "fake-key-a1b2"
OTHER_KEY = "other-key-c3d4"


@pytest.fixture(autouse=True)
def no_saved_keys(services) -> None:
    """The shared app fixture saves an OpenRouter key so replies work; these tests start with none."""
    asyncio.run(services.actions.provider_keys.remove("openrouter"))


def ask(tab, name: str, payload: dict) -> dict:
    tab.send_json(
        {"type": "panel.action", "request_id": "r1", "name": name, "payload": payload}
    )
    return events_until(tab, "panel.result")[-1]["result"]


def masks(result: dict) -> dict:
    return {row["provider"]: row["masked"] for row in result["providers"]}


def test_list_returns_five_rows_without_keys(client) -> None:
    # Changed: nothing (✅ baseline)
    # Then: five rows, all masked=None (AC1)
    with open_tab(client) as tab:
        tab.receive_json()
        result = ask(tab, "pk_list", {})

    assert list(masks(result)) == ["openrouter", "openai", "groq", "exa", "serpapi"]
    assert set(masks(result).values()) == {None}


def test_save_answers_with_the_mask_and_never_the_key(client) -> None:
    # Changed: (✅) pk_save groq "fake-key-a1b2"
    # Then: state saved, groq masked "••••a1b2", the key in no part of the answer (AC2, AC3)
    with open_tab(client) as tab:
        tab.receive_json()
        result = ask(tab, "pk_save", {"provider": "groq", "key": KEY})

    assert result["state"] == "saved"
    assert masks(result)["groq"] == "••••a1b2"
    assert KEY not in json.dumps(result)


def test_a_second_tab_lists_the_same_mask(client) -> None:
    # Changed: (✅) list from a second tab
    # Then: the same mask (AC3, AC4)
    with open_tab(client) as first:
        first.receive_json()
        ask(first, "pk_save", {"provider": "groq", "key": KEY})
    with open_tab(client) as second:
        second.receive_json()
        result = ask(second, "pk_list", {})

    assert masks(result)["groq"] == "••••a1b2"
    assert KEY not in json.dumps(result)


def test_replace_answers_with_the_new_mask(client) -> None:
    # Changed: (✅) save a second key
    # Then: the new mask (AC5)
    with open_tab(client) as tab:
        tab.receive_json()
        ask(tab, "pk_save", {"provider": "groq", "key": KEY})
        result = ask(tab, "pk_save", {"provider": "groq", "key": OTHER_KEY})

    assert masks(result)["groq"] == "••••c3d4"


def test_remove_answers_with_no_key_saved(client) -> None:
    # Changed: (✅) pk_remove
    # Then: state removed, masked=None (AC6)
    with open_tab(client) as tab:
        tab.receive_json()
        ask(tab, "pk_save", {"provider": "groq", "key": KEY})
        result = ask(tab, "pk_remove", {"provider": "groq"})

    assert result["state"] == "removed"
    assert masks(result)["groq"] is None


def test_empty_key_answers_paste_a_key_first(client) -> None:
    # Changed: ❌1 key "  "
    # Then: EMPTY_KEY "Paste a key first"; no row saved (AC7)
    with open_tab(client) as tab:
        tab.receive_json()
        result = ask(tab, "pk_save", {"provider": "groq", "key": "  "})
        listed = ask(tab, "pk_list", {})

    assert result == {
        "state": "error",
        "error": {"code": "EMPTY_KEY", "message": "Paste a key first"},
    }
    assert masks(listed)["groq"] is None


@pytest.mark.parametrize("payload", [{"provider": "groq"}, {"key": KEY}, {}])
def test_missing_fields_are_refused(client, payload) -> None:
    # Changed: ❌2 no key / no provider
    # Then: BAD_PAYLOAD; nothing saved (SEC7)
    with open_tab(client) as tab:
        tab.receive_json()
        result = ask(tab, "pk_save", payload)
        listed = ask(tab, "pk_list", {})

    assert result["error"]["code"] == "BAD_PAYLOAD"
    assert set(masks(listed).values()) == {None}


@pytest.mark.parametrize("key", [123, {}, ["a"]])
def test_non_text_key_is_refused(client, key) -> None:
    # Changed: ❌3 key 123 and key {}
    # Then: BAD_PAYLOAD
    with open_tab(client) as tab:
        tab.receive_json()
        result = ask(tab, "pk_save", {"provider": "groq", "key": key})

    assert result["error"]["code"] == "BAD_PAYLOAD"


def test_unknown_provider_is_refused(client) -> None:
    # Changed: ❌4 provider "x"
    # Then: BAD_PAYLOAD
    with open_tab(client) as tab:
        tab.receive_json()
        result = ask(tab, "pk_save", {"provider": "x", "key": KEY})
        removed = ask(tab, "pk_remove", {"provider": "x"})

    assert result["error"]["code"] == "BAD_PAYLOAD"
    assert removed["error"]["code"] == "BAD_PAYLOAD"


def test_fields_the_page_may_not_set_are_ignored(client) -> None:
    # Changed: ❌5 an extra masked field
    # Then: saved normally; the extra field ignored
    with open_tab(client) as tab:
        tab.receive_json()
        result = ask(
            tab,
            "pk_save",
            {"provider": "groq", "key": KEY, "masked": "hacked", "source": "env"},
        )

    assert masks(result)["groq"] == "••••a1b2"


def test_a_crash_answers_with_the_generic_error_and_no_key(
    client, services, monkeypatch
) -> None:
    # Changed: ❌6 the service raises with the key in its text
    # Then: the generic text; the key in no event (SEC2)
    async def crash(_provider: str, pasted: str) -> None:
        raise RuntimeError(f"disk said no about {pasted}")

    monkeypatch.setattr(services.actions.provider_keys, "save", crash)
    with open_tab(client) as tab:
        tab.receive_json()
        result = ask(tab, "pk_save", {"provider": "groq", "key": KEY})

    assert result == {
        "state": "error",
        "error": {"code": "INTERNAL", "message": dispatch.GENERIC_FAILURE},
    }
    assert KEY not in json.dumps(result)


def ask_save(tab, provider: str) -> None:
    """Send a save of a fake key for `provider`; the frames come back through events_until."""
    tab.send_json(
        {
            "type": "panel.action",
            "request_id": "r1",
            "name": "pk_save",
            "payload": {"provider": provider, "key": f"fake-{provider}-key-0000"},
        }
    )


# Shared setup, to be built as fixtures: open_tab, OpenAI key not saved


def test_saving_the_openai_key_adds_its_models_to_open_chats(provider_app) -> None:
    with open_tab(provider_app.client) as tab:
        tab.receive_json()
        ask_save(tab, "openai")
        events = events_until(tab, "panel.result")

    pushed = [event for event in events if event["type"] == "pickers.changed"]
    assert pushed and {
        option["group"] for option in model_picker(pushed[-1])["options"]
    } == {"OpenAI API"}


def test_removing_the_key_removes_them(provider_app) -> None:
    provider_app.save_keys("openai")
    with open_tab(provider_app.client) as tab:
        tab.receive_json()
        tab.send_json(
            {
                "type": "panel.action",
                "request_id": "r2",
                "name": "pk_remove",
                "payload": {"provider": "openai"},
            }
        )
        events = events_until(tab, "panel.result")

    pushed = [event for event in events if event["type"] == "pickers.changed"]
    assert pushed and model_picker(pushed[-1])["options"] == []


def test_saving_an_openrouter_key_does_not_refetch_openai(provider_app) -> None:
    with open_tab(provider_app.client) as tab:
        tab.receive_json()
        ask_save(tab, "openai")
        events_until(tab, "panel.result")
        lists_before = len(provider_app.openai.requests)
        ask_save(tab, "openrouter")
        events_until(tab, "panel.result")

    assert len(provider_app.openai.requests) == lists_before


def test_a_failed_save_does_not_refresh(provider_app) -> None:
    with open_tab(provider_app.client) as tab:
        tab.receive_json()
        tab.send_json(
            {
                "type": "panel.action",
                "request_id": "r3",
                "name": "pk_save",
                "payload": {"provider": "openai", "key": "x"},
            }
        )
        events = events_until(tab, "panel.result")

    assert events[-1]["result"]["state"] == "error"
    assert "pickers.changed" not in [event["type"] for event in events]
