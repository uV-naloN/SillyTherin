"""Group 4 — the two actions through the real socket (AC2, AC3)."""

import pytest

from tests.fakes.app import events_until, open_tab

# Baseline: an open tab and nothing chosen


def ask(tab, name: str, payload: dict) -> dict:
    tab.send_json(
        {"type": "panel.action", "request_id": "r1", "name": name, "payload": payload}
    )
    return events_until(tab, "panel.result")[-1]["result"]


def test_ws_get_starts_with_duckduckgo(client) -> None:
    # Changed: nothing (✅ baseline)
    # Then: {provider: "duckduckgo"}
    with open_tab(client) as tab:
        tab.receive_json()
        assert ask(tab, "ws_get", {}) == {"provider": "duckduckgo"}


def test_ws_set_saves_and_a_second_tab_or_workspace_sees_it(client) -> None:
    # Changed: (✅) ws_set exa, list from a second tab
    # Then: state saved; the second tab says exa
    with open_tab(client) as first, open_tab(client) as second:
        first.receive_json()
        second.receive_json()
        assert ask(first, "ws_set", {"provider": "exa"}) == {
            "state": "saved",
            "provider": "exa",
        }
        assert ask(second, "ws_get", {}) == {"provider": "exa"}


@pytest.mark.parametrize(
    "payload", [{"provider": "x"}, {}, {"provider": 123}, {"provider": ""}]
)
def test_unknown_missing_or_non_text_provider_is_refused(client, payload: dict) -> None:
    # Changed: ❌1-2 provider "x", {}, 123, ""
    # Then: BAD_PAYLOAD; the choice stays DuckDuckGo
    with open_tab(client) as tab:
        tab.receive_json()
        result = ask(tab, "ws_set", payload)
        assert result["state"] == "error" and result["error"]["code"] == "BAD_PAYLOAD"
        assert ask(tab, "ws_get", {}) == {"provider": "duckduckgo"}


def test_extra_fields_are_ignored(client) -> None:
    # Changed: ❌3 an extra field
    # Then: saved normally
    with open_tab(client) as tab:
        tab.receive_json()
        assert ask(tab, "ws_set", {"provider": "serpapi", "role": "admin"}) == {
            "state": "saved",
            "provider": "serpapi",
        }


def test_a_crash_answers_the_generic_error(
    client, services, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Changed: ❌4 the service raises
    # Then: the generic text, no traceback
    def crash(provider: str) -> str:
        raise RuntimeError("secret /etc/path")

    monkeypatch.setattr(services.actions.search, "choose", crash)
    with open_tab(client) as tab:
        tab.receive_json()
        result = ask(tab, "ws_set", {"provider": "exa"})

    assert result == {
        "state": "error",
        "error": {
            "code": "INTERNAL",
            "message": "Something went wrong; see the app log.",
        },
    }
