"""CH-2: reopen a saved chat and see its whole conversation, work steps included."""

import pytest
from starlette.websockets import WebSocketDisconnect

from sillytherin_agent.features.projects import service as project_service
from tests.fakes.app import OWN_HOST, OWN_PAGE, events_until, open_tab, send_message
from tests.fakes.scripted_chat_model import HANG, text_chunk, tool_call_chunk
from tests.features.chat_history.test_socket_flow import (
    open_project_tab,
    stored_messages,
    wait_until,
)

NOT_FOUND_TOAST = {
    "type": "toast",
    "kind": "warning",
    "text": "This chat no longer exists",
}


def open_saved_tab(client, chat_id: str, project_id: str):
    """The second socket a click on a saved chat opens."""
    url = f"/ws/chat?chat_id={chat_id}&open=1&project_id={project_id}"
    return client.websocket_connect(url, headers={"origin": OWN_PAGE, "host": OWN_HOST})


def seed_answered_chat(
    saved_chats, workspace_id: str, chat_id: str, *, with_work: bool = True
) -> None:
    """A chat as an earlier run of the app left it: one question, one search round, one answer."""
    saved_chats.start_chat(
        workspace_id,
        chat_id,
        "Weather in Hanoi",
        {"role": "user", "content": "Weather in Hanoi"},
    )
    rows = [{"role": "user", "content": "Weather in Hanoi"}]
    if with_work:
        rows += [
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "t1",
                        "type": "function",
                        "function": {"name": "web_search", "arguments": "{}"},
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "t1",
                "content": "for the model",
                "title": "Web search: hanoi",
                "display_output": "3 results",
            },
        ]
    rows.append(
        {
            "role": "assistant",
            "content": "Sunny.",
            "thinking": "Let me search.",
            "work_label": "2 steps · 4s",
        }
    )
    saved_chats.save_turn(chat_id, 0, rows)


def script_one_search(monkeypatch, model, *, answer: str = "Done") -> None:
    from sillytherin_agent.features.web.tools import web_search

    async def found(query: str, runtime: object) -> tuple[str, str]:
        return "results for the model", "3 results (shown on screen)"

    monkeypatch.setattr(web_search.web_search, "coroutine", found)
    model.scripts += [
        [tool_call_chunk("web_search", {"query": "hanoi"})],
        [text_chunk(answer)],
    ]


# ---- the turn saves what the live view showed


def test_finished_turn_saves_step_title_output_and_work_label(
    client, model, services, monkeypatch
) -> None:
    # Baseline: one answered question that used one search tool
    script_one_search(monkeypatch, model)
    with open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, "Weather in Hanoi")
        events = events_until(tab, "reply.ended")
    live_step = next(e for e in events if e["type"] == "step.done")
    live_label = next(e for e in events if e["type"] == "group.done")["label"]

    entries = stored_messages(services.root, chat_id)  # changed: read what was saved

    tool_row = next(e for e in entries if e["role"] == "tool")
    assert (
        tool_row["content"] == "results for the model"
    )  # the model still sees its own text
    assert tool_row["title"] == live_step["title"]
    assert (
        tool_row["display_output"]
        == live_step["output"]
        == "3 results (shown on screen)"
    )
    assert entries[-1]["work_label"] == live_label


# ---- reopen by connecting with open=1


def test_reopening_a_saved_chat_sends_its_conversation_with_work_steps(
    client, services, saved_chats
) -> None:
    # Baseline: a saved chat nothing in memory knows about (as after an app restart)
    alpha = project_service.create_project("Alpha", services.root)
    seed_answered_chat(saved_chats, alpha.id, "c1")

    with open_saved_tab(client, "c1", alpha.id) as tab:  # changed: click the chat
        first = tab.receive_json()

    assert (
        first["type"] == "session.ready"
    )  # not chat.closed: no "The app restarted" notice
    assert first["chat_id"] == "c1"
    assert first["has_more_before"] is False
    assert first["messages"][0] == {
        "role": "user",
        "text": "Weather in Hanoi",
        "index": 0,
    }
    reply = first["messages"][1]
    assert (reply["role"], reply["text"], reply["index"]) == ("assistant", "Sunny.", 1)
    assert reply["group"] == {
        "label": "2 steps · 4s",
        "thinking": "Let me search.",
        "steps": [{"title": "Web search: hanoi", "output": "3 results"}],
    }


def test_a_chat_that_was_deleted_toasts_refreshes_the_list_and_closes(
    client, services, saved_chats
) -> None:
    alpha = project_service.create_project("Alpha", services.root)

    with open_saved_tab(client, "gone", alpha.id) as tab:
        toast = tab.receive_json()
        changed = tab.receive_json()
        with pytest.raises(WebSocketDisconnect):
            tab.receive_json()

    assert toast == NOT_FOUND_TOAST
    assert changed["type"] == "chats.changed" and changed["chat_groups"] == []


def test_a_chat_of_another_workspace_is_not_found_even_when_it_is_open_in_memory(
    client, model, services
) -> None:
    # Baseline: b1 was started in workspace beta and its tab is still open, so the server holds it in memory
    alpha = project_service.create_project("Alpha", services.root)
    beta = project_service.create_project("Beta", services.root)
    model.scripts.append([text_chunk("Hello")])
    with open_project_tab(client, beta.id) as owner:
        beta_chat_id = owner.receive_json()["chat_id"]
        send_message(owner, "A beta question")
        events_until(owner, "reply.ended")

        with open_saved_tab(
            client, beta_chat_id, alpha.id
        ) as tab:  # changed: ask for it through alpha
            first = tab.receive_json()

    assert first == NOT_FOUND_TOAST


def test_a_chat_open_in_another_tab_can_be_opened_again(
    client, model, services
) -> None:
    alpha = project_service.create_project("Alpha", services.root)
    model.scripts.append([text_chunk("Hello")])
    with open_project_tab(client, alpha.id) as owner:
        chat_id = owner.receive_json()["chat_id"]
        send_message(owner, "An alpha question")
        events_until(owner, "reply.ended")

        with open_saved_tab(client, chat_id, alpha.id) as tab:
            ready = tab.receive_json()

    assert ready["type"] == "session.ready" and ready["chat_id"] == chat_id
    assert [m["text"] for m in ready["messages"]] == ["An alpha question", "Hello"]


def test_opening_does_not_change_last_active_or_the_list_order(
    client, services, saved_chats
) -> None:
    alpha = project_service.create_project("Alpha", services.root)
    seed_answered_chat(saved_chats, alpha.id, "c1")
    seed_answered_chat(saved_chats, alpha.id, "c2")  # newer than c1
    before = [chat.id for chat in saved_chats.list_chat_groups()[0].chats]

    with open_saved_tab(client, "c1", alpha.id) as tab:
        tab.receive_json()

    assert before == ["c2", "c1"]
    assert [chat.id for chat in saved_chats.list_chat_groups()[0].chats] == before


@pytest.mark.parametrize("chat_id", ["", "x" * 65])
def test_open_rejects_an_empty_or_overlong_chat_id(client, services, chat_id) -> None:
    alpha = project_service.create_project("Alpha", services.root)

    with open_saved_tab(client, chat_id, alpha.id) as tab:
        first = tab.receive_json()

    assert first["type"] == "error" and first["code"] == "BAD_EVENT"


# ---- long chats come in pages of 50


def seed_long_chat(saved_chats, workspace_id: str, turns: int = 60) -> None:
    saved_chats.start_chat(
        workspace_id, "long", "Long chat", {"role": "user", "content": "q0"}
    )
    rows = []
    for n in range(turns):
        rows += [
            {"role": "user", "content": f"q{n}"},
            {"role": "assistant", "content": f"a{n}"},
        ]
    saved_chats.save_turn("long", 0, rows)


def test_a_long_chat_opens_with_its_newest_50_messages(
    client, services, saved_chats
) -> None:
    alpha = project_service.create_project("Alpha", services.root)
    seed_long_chat(saved_chats, alpha.id)  # 120 messages

    with open_saved_tab(client, "long", alpha.id) as tab:
        ready = tab.receive_json()

    assert [m["index"] for m in ready["messages"]] == list(range(70, 120))
    assert ready["messages"][-1]["text"] == "a59"
    assert ready["has_more_before"] is True


def test_earlier_messages_come_page_by_page_until_the_start(
    client, services, saved_chats
) -> None:
    alpha = project_service.create_project("Alpha", services.root)
    seed_long_chat(saved_chats, alpha.id)

    with open_saved_tab(client, "long", alpha.id) as tab:
        tab.receive_json()
        tab.send_json({"type": "chat.history.before", "before_index": 70})
        middle = events_until(tab, "chat.history.page")[-1]
        tab.send_json({"type": "chat.history.before", "before_index": 20})
        first = events_until(tab, "chat.history.page")[-1]

    assert [m["index"] for m in middle["messages"]] == list(range(20, 70))
    assert middle["has_more_before"] is True
    assert [m["index"] for m in first["messages"]] == list(range(20)) and first[
        "has_more_before"
    ] is False


def test_a_negative_page_cursor_is_refused(client, services, saved_chats) -> None:
    alpha = project_service.create_project("Alpha", services.root)
    seed_long_chat(saved_chats, alpha.id)

    with open_saved_tab(client, "long", alpha.id) as tab:
        tab.receive_json()
        tab.send_json({"type": "chat.history.before", "before_index": -1})
        error = events_until(tab, "error")[-1]

    assert error["code"] == "BAD_EVENT"


# ---- a turn cut off by the app stopping keeps its finished steps


def test_stopping_the_app_saves_the_finished_steps_of_a_running_reply(
    client, model, services, sessions, monkeypatch
) -> None:
    # Baseline: round 1 is a finished search; round 2 has streamed "Part" and is still running
    from sillytherin_agent.features.web.tools import web_search

    async def found(query: str, runtime: object) -> tuple[str, str]:
        return "for the model", "3 results (shown on screen)"

    monkeypatch.setattr(web_search.web_search, "coroutine", found)
    alpha = project_service.create_project("Alpha", services.root)
    model.scripts += [
        [tool_call_chunk("web_search", {"query": "hanoi"})],
        [text_chunk("Part"), HANG],
    ]
    with open_project_tab(client, alpha.id) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, "Weather in Hanoi")
        events_until(tab, "reply.delta")

        client.portal.call(
            sessions.flush_interrupted
        )  # changed: the app is shutting down

        saved = stored_messages(services.root, chat_id)
        tab.send_json(
            {"type": "chat.stop"}
        )  # the running reply is cancelled, as when the process ends
        events_until(tab, "reply.ended")

    wait_until(
        lambda: not sessions.is_open(chat_id)
    )  # nothing of the chat is left in memory
    assert [e["role"] for e in saved] == ["user", "assistant", "tool", "assistant"]
    assert saved[2]["display_output"] == "3 results (shown on screen)"
    assert (saved[3]["content"], saved[3]["interruption_reason"]) == (
        "Part",
        "app_stopped",
    )
    assert (
        stored_messages(services.root, chat_id) == saved
    )  # the cancelled turn did not save over it
    with open_saved_tab(client, chat_id, alpha.id) as reopened:
        ready = reopened.receive_json()
    reply = ready["messages"][1]
    assert (reply["text"], reply["interruption_reason"]) == ("Part", "app_stopped")
    assert [step["output"] for step in reply["group"]["steps"]] == [
        "3 results (shown on screen)"
    ]


def seed_big_chat(
    saved_chats, workspace_id: str, chat_id: str, turns: int = 6, chars: int = 150
) -> None:
    """A saved chat of `turns` question-and-answer pairs, each message `chars` characters long; the first question starts with FIRST-QUESTION."""
    saved_chats.start_chat(
        workspace_id, chat_id, "Big chat", {"role": "user", "content": "FIRST-QUESTION"}
    )
    rows = []
    for n in range(turns):
        question = "FIRST-QUESTION" if n == 0 else f"q{n}"
        rows += [
            {"role": "user", "content": question.ljust(chars, "x")},
            {"role": "assistant", "content": f"a{n}".ljust(chars, "x")},
        ]
    saved_chats.save_turn(chat_id, 0, rows)


# ---- Continue a long reopened chat · API
# Baseline: Given workspace alpha with a saved chat of 6 turns (the first question starts with FIRST-QUESTION), a restarted app, the chat reopened, and a model that answers "ok"


def test_a_long_reopened_chat_is_sent_whole_and_gets_a_reply(
    client, model, services, saved_chats
) -> None:
    # Changed: nothing
    # Then: the reply is "ok", no toast came before it, and the model got the system prompt, all 12 saved messages and the new one
    alpha = project_service.create_project("Alpha", services.root)
    seed_big_chat(saved_chats, alpha.id, "big")
    model.scripts.append([text_chunk("ok")])

    with open_saved_tab(client, "big", alpha.id) as tab:
        tab.receive_json()
        send_message(tab, "now split that by year")
        events = events_until(tab, "reply.ended")

    assert events[-1]["text"] == "ok"
    assert all(event["type"] != "toast" for event in events)
    sent = model.requests[0]["messages"]
    assert len(sent) == 14 and sent[-1] == {
        "role": "user",
        "content": "now split that by year",
    }
    assert any("FIRST-QUESTION" in message["content"] for message in sent)


def test_the_database_keeps_every_message_and_adds_only_the_new_ones(
    client, model, services, saved_chats
) -> None:
    # Changed: nothing
    # Then: the 12 saved rows are unchanged, two new rows follow, and the list still has one entry for the chat
    alpha = project_service.create_project("Alpha", services.root)
    seed_big_chat(saved_chats, alpha.id, "big")
    seeded = stored_messages(services.root, "big")
    model.scripts.append([text_chunk("ok")])

    with open_saved_tab(client, "big", alpha.id) as tab:
        tab.receive_json()
        send_message(tab, "now split that by year")
        events_until(tab, "reply.ended")
        wait_until(lambda: len(stored_messages(services.root, "big")) == 14)

    stored = stored_messages(services.root, "big")
    assert stored[:12] == seeded and len(seeded) == 12
    assert [entry["role"] for entry in stored[12:]] == ["user", "assistant"]
    assert [
        chat.id for group in saved_chats.list_chat_groups() for chat in group.chats
    ] == ["big"]
