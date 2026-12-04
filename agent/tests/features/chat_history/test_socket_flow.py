"""Saved chat history over WebSocket: lifecycle, summaries, workspace isolation, multi-tab sync, and failure safety."""

import asyncio
import logging
import time
from contextlib import ExitStack

import pytest
from sqlalchemy import text
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from sillytherin_agent import config
from sillytherin_agent.agent import tool_kit as approval
from sillytherin_agent.api.app import ServerSettings, create_app
from sillytherin_agent.api.connection import POLICY_VIOLATION
from sillytherin_agent.api.pushes import ChatListRegistry
from sillytherin_agent.api.sessions import ChatSessions
from sillytherin_agent.db import engine as db
from sillytherin_agent.features.chat_history.constants import CHAT_TITLE_MAX_CHARS
from sillytherin_agent.features.chat_history.repository import SqlSavedChats
from sillytherin_agent.features.chat_history.service import ChatHistoryService
from sillytherin_agent.features.projects import service as project_service
from tests.fakes.app import (
    OWN_HOST,
    OWN_PAGE,
    PORT,
    events_until,
    next_event_after_probe,
    open_tab,
    send_message,
)
from tests.fakes.scripted_chat_model import (
    HANG,
    text_chunk,
    tool_call_chunk,
)


def open_project_tab(
    client: TestClient, project_id: str | None = None, chat_id: str | None = None
):
    params = []
    if chat_id is not None:
        params.append(f"chat_id={chat_id}")
    if project_id is not None:
        params.append(f"project_id={project_id}")
    query = f"?{'&'.join(params)}" if params else ""
    return client.websocket_connect(
        f"/ws/chat{query}", headers={"origin": OWN_PAGE, "host": OWN_HOST}
    )


def wait_until(predicate, *, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("Condition was not met before timeout")


def stored_messages(root, chat_id: str) -> list[dict]:
    with db.database_for(root).connect() as connection:
        rows = (
            connection.execute(
                text(
                    "SELECT cm.entry FROM chat_messages cm "
                    "JOIN chats c ON c.pk = cm.chat_pk "
                    "WHERE c.slug = :slug ORDER BY cm.position"
                ),
                {"slug": chat_id},
            )
            .scalars()
            .all()
        )
    import json

    return [json.loads(row) if isinstance(row, str) else row for row in rows]


def stored_title(root, chat_id: str) -> str | None:
    with db.database_for(root).connect() as connection:
        return connection.execute(
            text("SELECT title FROM chats WHERE slug = :slug"), {"slug": chat_id}
        ).scalar_one_or_none()


# ---- Group 1: First-message save, refusal, turn outcomes, and restart


def test_first_message_lists_the_chat_in_its_workspace(
    client, model, saved_chats
) -> None:
    model.scripts.append([text_chunk("Hello")])
    with open_tab(client) as tab:
        ready = tab.receive_json()
        assert ready["chat_groups"] == []
        send_message(tab, "Compare churn by region")
        events = events_until(tab, "reply.ended")

    types = [e["type"] for e in events]
    assert "chats.changed" in types
    assert types.index("chats.changed") < types.index("reply.started")
    first_change = next(e for e in events if e["type"] == "chats.changed")
    assert (
        first_change["chat_groups"][0]["chats"][0]["title"] == "Compare churn by region"
    )
    assert len(saved_chats.list_chat_groups()[0].chats) == 1


def test_opening_a_chat_without_sending_lists_nothing(client, saved_chats) -> None:
    with open_tab(client) as tab:
        ready = tab.receive_json()
    assert ready["chat_groups"] == []
    assert saved_chats.list_chat_groups() == []


def test_a_refused_message_saves_nothing(client, saved_chats) -> None:
    with open_tab(client) as tab:
        tab.receive_json()
        send_message(tab, "")
        error = tab.receive_json()
        probe = next_event_after_probe(tab)

    assert error["type"] == "error" and error["code"] == "BAD_EVENT"
    assert probe["type"] == "error"
    assert saved_chats.list_chat_groups() == []


def test_a_message_refused_while_busy_adds_no_second_chat(
    client, model, saved_chats, title_writer
) -> None:
    title_writer.error = RuntimeError("skip")
    model.scripts.append([text_chunk("Hel"), HANG])
    with open_tab(client) as tab:
        tab.receive_json()
        send_message(tab, "First question")
        events_until(tab, "reply.started")
        send_message(tab, "Second question")
        busy = events_until(tab, "error")[-1]
        tab.send_json({"type": "chat.stop"})
        events_until(tab, "reply.ended")

    assert busy["type"] == "error" and busy["code"] == "BUSY"
    groups = saved_chats.list_chat_groups()
    assert len(groups) == 1 and len(groups[0].chats) == 1
    assert groups[0].chats[0].title == "First question"


def test_closing_the_tab_before_sending_lists_nothing(
    client, sessions, saved_chats
) -> None:
    with open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
    wait_until(lambda: not sessions.is_open(chat_id))
    assert saved_chats.list_chat_groups() == []


def test_chat_is_listed_while_its_first_reply_is_still_running(
    client, model, saved_chats
) -> None:
    model.scripts.append([text_chunk("Hel"), HANG])
    with open_tab(client) as tab:
        tab.receive_json()
        send_message(tab, "Long running analysis")
        events = events_until(tab, "reply.started")
        assert any(e["type"] == "chats.changed" for e in events)
        assert len(saved_chats.list_chat_groups()[0].chats) == 1
        tab.send_json({"type": "chat.stop"})
        events_until(tab, "reply.ended")


def test_chat_is_listed_when_its_first_reply_fails(
    client, model, services, saved_chats
) -> None:
    model.scripts.append(RuntimeError("upstream down"))
    with open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, "Broken question")
        events_until(tab, "reply.ended")

    assert len(saved_chats.list_chat_groups()[0].chats) == 1
    entries = stored_messages(services.root, chat_id)
    assert entries[0] == {"role": "user", "content": "Broken question"}
    assert entries[-1]["role"] == "assistant"
    assert "Error:" in entries[-1]["content"]


def test_stopped_reply_saves_only_what_was_shown(
    client, model, services, monkeypatch
) -> None:
    from sillytherin_agent.features.web.tools import web_search

    async def slow_search(query: str, runtime: object) -> tuple[str, str]:
        return "results", "1 result"

    monkeypatch.setattr(web_search.web_search, "coroutine", slow_search)
    model.scripts += [
        [tool_call_chunk("web_search", {"query": "x"})],
        [text_chunk("Hel"), HANG],
    ]
    with open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, "Search then stop")
        events_until(tab, "reply.delta")
        tab.send_json({"type": "chat.stop"})
        events_until(tab, "reply.ended")

    entries = stored_messages(services.root, chat_id)
    assert entries[0] == {"role": "user", "content": "Search then stop"}
    assert entries[-1] == {"role": "assistant", "content": "Hel"}


def test_saved_history_keeps_messages_answers_and_tool_rounds(
    client, model, services, monkeypatch
) -> None:
    from sillytherin_agent.features.web.tools import web_search

    async def found(query: str, runtime: object) -> tuple[str, str]:
        return "results", "3 results"

    monkeypatch.setattr(web_search.web_search, "coroutine", found)
    model.scripts += [
        [tool_call_chunk("web_search", {"query": "hanoi"})],
        [text_chunk("Done")],
    ]
    with open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, "Weather in Hanoi")
        events_until(tab, "reply.ended")

    entries = stored_messages(services.root, chat_id)
    roles = [entry["role"] for entry in entries]
    assert "system" not in roles
    assert roles == ["user", "assistant", "tool", "assistant"]
    assert entries[-1]["content"] == "Done"


def test_saved_chat_is_listed_after_an_app_restart(services, model, tmp_path) -> None:
    model.scripts.append([text_chunk("Hello")])
    saved_chats = SqlSavedChats(services.root, lambda: "2026-01-01T00:00:00Z")
    sessions1 = ChatSessions(
        services.actions,
        services.run_reply,
        grace_seconds=0.2,
        chat_history=ChatHistoryService(saved_chats),
        chat_lists=ChatListRegistry(),
    )
    app1 = create_app(
        ServerSettings(port=PORT, page_dir=tmp_path / "page"),
        type(
            "C",
            (),
            {
                "workspace": services.workspace,
                "sessions": sessions1,
                "additional_lifespan": services.actions.kaggle_account
                and __import__("contextlib").nullcontext,
            },
        )(),
    )
    with TestClient(app1, base_url=OWN_PAGE) as client1, open_tab(client1) as tab:
        old_chat_id = tab.receive_json()["chat_id"]
        send_message(tab, "Survive restart")
        events_until(tab, "reply.ended")

    db.close_database(services.root)
    saved_chats2 = SqlSavedChats(services.root, lambda: "2026-01-01T00:00:01Z")
    sessions2 = ChatSessions(
        services.actions,
        services.run_reply,
        grace_seconds=0.2,
        chat_history=ChatHistoryService(saved_chats2),
        chat_lists=ChatListRegistry(),
    )
    app2 = create_app(
        ServerSettings(port=PORT, page_dir=tmp_path / "page"),
        type(
            "C",
            (),
            {
                "workspace": services.workspace,
                "sessions": sessions2,
                "additional_lifespan": __import__("contextlib").nullcontext,
            },
        )(),
    )
    with (
        TestClient(app2, base_url=OWN_PAGE) as client2,
        open_tab(client2, chat_id=old_chat_id) as tab2,
    ):
        closed = tab2.receive_json()
        ready = tab2.receive_json()

    assert closed["type"] == "chat.closed"
    assert ready["type"] == "session.ready"
    assert ready["chat_groups"][0]["chats"][0]["id"] == old_chat_id


# ---- Group 2: Summary title lifecycle & sanitization


def test_summary_replaces_the_first_message_as_the_name(
    client, model, services, title_writer
) -> None:
    title_writer.reply = "Customer churn by region 2025"
    model.scripts.append([text_chunk("Hello")])
    question = "Can you compare customer churn across our regions for 2025?"
    with open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, question)
        events_until(tab, "reply.ended")
        wait_until(
            lambda: (
                stored_title(services.root, chat_id) == "Customer churn by region 2025"
            )
        )
        next_event_after_probe(tab)

    assert stored_title(services.root, chat_id) == "Customer churn by region 2025"


def chats_changed_until_named(tab, chat_id: str) -> list[dict]:
    """Every `chats.changed` frame up to and including the first that shows the chat's name as final."""
    frames = []
    while True:
        frames.append(events_until(tab, "chats.changed")[-1])
        if not listed_chat(frames[-1], chat_id)["is_naming"]:
            return frames


def listed_chat(frame: dict, chat_id: str) -> dict:
    return next(
        chat
        for group in frame["chat_groups"]
        for chat in group["chats"]
        if chat["id"] == chat_id
    )


def without_activity(chat: dict) -> dict:
    """A listed chat without its replying marker, which depends on whether the reply has ended yet."""
    return {key: value for key, value in chat.items() if key != "activity"}


def test_chat_is_marked_naming_until_the_summary_arrives(
    client, model, services, title_writer
) -> None:
    title_writer.reply = "Customer churn by region 2025"
    model.scripts.append([text_chunk("Hello")])
    with open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, "Can you compare customer churn across our regions for 2025?")
        frames = chats_changed_until_named(tab, chat_id)
        first, second = frames[0], frames[-1]

    assert listed_chat(first, chat_id)["is_naming"] is True
    assert without_activity(listed_chat(second, chat_id)) == {
        "id": chat_id,
        "title": "Customer churn by region 2025",
        "is_naming": False,
    }


def test_failed_summary_stops_the_naming_animation_with_the_first_message(
    client, model, title_writer
) -> None:
    title_writer.error = RuntimeError("provider down")
    model.scripts.append([text_chunk("Hello")])
    with open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, "Keep this fallback title")
        frames = chats_changed_until_named(tab, chat_id)
        first, second = frames[0], frames[-1]

    assert listed_chat(first, chat_id)["is_naming"] is True
    assert without_activity(listed_chat(second, chat_id)) == {
        "id": chat_id,
        "title": "Keep this fallback title",
        "is_naming": False,
    }


def test_slow_summary_stops_the_naming_animation_at_the_timeout(
    client, model, title_writer, monkeypatch
) -> None:
    from sillytherin_agent.features.chat_history import service as chat_history_service

    monkeypatch.setattr(chat_history_service, "TITLE_TIMEOUT_SECONDS", 0.05)
    title_writer.hang = True
    model.scripts.append([text_chunk("Hello")])
    with open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, "Slow summary question")
        frames = chats_changed_until_named(tab, chat_id)
        first, second = frames[0], frames[-1]

    assert listed_chat(first, chat_id)["is_naming"] is True
    assert without_activity(listed_chat(second, chat_id)) == {
        "id": chat_id,
        "title": "Slow summary question",
        "is_naming": False,
    }


def test_empty_summary_stops_the_naming_animation_with_the_first_message(
    client, model, title_writer
) -> None:
    title_writer.reply = '  ""  '
    model.scripts.append([text_chunk("Hello")])
    with open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, "Empty summary question")
        second = chats_changed_until_named(tab, chat_id)[-1]

    assert without_activity(listed_chat(second, chat_id)) == {
        "id": chat_id,
        "title": "Empty summary question",
        "is_naming": False,
    }


def test_a_tab_opened_while_a_chat_is_being_named_sees_it_naming(
    client, model, title_writer
) -> None:
    title_writer.hang = True
    model.scripts.append([text_chunk("Hello")])
    with open_tab(client) as first_tab:
        chat_id = first_tab.receive_json()["chat_id"]
        send_message(first_tab, "Still naming")
        events_until(first_tab, "reply.ended")
        with open_tab(client) as second_tab:
            ready = second_tab.receive_json()

    assert listed_chat(ready, chat_id)["is_naming"] is True


def test_a_restart_during_naming_leaves_the_cut_first_message_as_the_name(
    services, model, title_writer, tmp_path
) -> None:
    title_writer.hang = True
    model.scripts.append([text_chunk("Hello")])
    saved_chats = SqlSavedChats(services.root, lambda: "2026-01-01T00:00:00Z")
    sessions1 = ChatSessions(
        services.actions,
        services.run_reply,
        grace_seconds=0.2,
        chat_history=ChatHistoryService(saved_chats, title_writer),
        chat_lists=ChatListRegistry(),
    )
    container1 = type(
        "C",
        (),
        {
            "workspace": services.workspace,
            "sessions": sessions1,
            "additional_lifespan": __import__("contextlib").nullcontext,
        },
    )()
    with (
        TestClient(
            create_app(
                ServerSettings(port=PORT, page_dir=tmp_path / "page"), container1
            ),
            base_url=OWN_PAGE,
        ) as client1,
        open_tab(client1) as tab,
    ):
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, "Restart while naming")
        events_until(tab, "reply.ended")

    db.close_database(services.root)
    sessions2 = ChatSessions(
        services.actions,
        services.run_reply,
        grace_seconds=0.2,
        chat_history=ChatHistoryService(
            SqlSavedChats(services.root, lambda: "2026-01-01T00:00:01Z")
        ),
        chat_lists=ChatListRegistry(),
    )
    container2 = type(
        "C",
        (),
        {
            "workspace": services.workspace,
            "sessions": sessions2,
            "additional_lifespan": __import__("contextlib").nullcontext,
        },
    )()
    with (
        TestClient(
            create_app(
                ServerSettings(port=PORT, page_dir=tmp_path / "page"), container2
            ),
            base_url=OWN_PAGE,
        ) as client2,
        open_tab(client2) as tab2,
    ):
        ready = tab2.receive_json()

    assert without_activity(listed_chat(ready, chat_id)) == {
        "id": chat_id,
        "title": "Restart while naming",
        "is_naming": False,
    }


def test_summary_is_asked_once_with_only_the_first_message_and_no_tools(
    client, model, services, title_writer
) -> None:
    model.scripts += [[text_chunk("One")], [text_chunk("Two")]]
    with open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, "First question")
        events_until(tab, "reply.ended")
        wait_until(lambda: len(title_writer.calls) == 1)
        send_message(tab, "Second question")
        events_until(tab, "reply.ended")

    assert title_writer.calls == [("First question", config.settings().model)]
    assert stored_title(services.root, chat_id) == "Customer churn by region 2025"


def test_summary_still_arrives_after_the_tab_closes(
    client, model, services, title_writer
) -> None:
    title_writer.reply = "Closed tab summary"
    model.scripts.append([text_chunk("Hello")])
    with open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, "First question")
    wait_until(lambda: stored_title(services.root, chat_id) == "Closed tab summary")


def test_failed_summary_keeps_the_first_message_as_the_name(
    client, model, services, title_writer, caplog
) -> None:
    title_writer.error = RuntimeError("secret-provider-detail")
    model.scripts.append([text_chunk("Hello")])
    with caplog.at_level(logging.WARNING), open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, "Keep this fallback title")
        events = events_until(tab, "reply.ended")
        wait_until(lambda: len(title_writer.calls) == 1)

    assert stored_title(services.root, chat_id) == "Keep this fallback title"
    assert not any(e["type"] == "toast" for e in events)
    assert "secret-provider-detail" not in caplog.text


def test_slow_summary_times_out_and_keeps_the_first_message(
    client, model, services, title_writer, monkeypatch
) -> None:
    from sillytherin_agent.features.chat_history import service as chat_history_service

    monkeypatch.setattr(chat_history_service, "TITLE_TIMEOUT_SECONDS", 0.05)
    title_writer.hang = True
    model.scripts.append([text_chunk("Hello")])
    with open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, "Slow summary question")
        events_until(tab, "reply.ended")
        time.sleep(0.1)

    assert stored_title(services.root, chat_id) == "Slow summary question"


def test_later_messages_do_not_rename_the_chat(
    client, model, services, title_writer
) -> None:
    title_writer.reply = "Initial summary"
    model.scripts += [[text_chunk("One")], [text_chunk("Two")]]
    with open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, "First question")
        events_until(tab, "reply.ended")
        wait_until(lambda: stored_title(services.root, chat_id) == "Initial summary")
        title_writer.reply = "Different summary"
        send_message(tab, "Now by month")
        events_until(tab, "reply.ended")

    assert stored_title(services.root, chat_id) == "Initial summary"
    assert len(title_writer.calls) == 1


def test_full_first_message_is_not_stored_as_the_name(
    client, model, services, title_writer
) -> None:
    title_writer.error = RuntimeError("fail")
    model.scripts.append([text_chunk("Hello")])
    huge = "x" * 5000
    with open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, huge)
        events_until(tab, "reply.ended")

    title = stored_title(services.root, chat_id)
    assert title is not None and len(title) == CHAT_TITLE_MAX_CHARS
    assert stored_messages(services.root, chat_id)[0]["content"] == huge


def test_summary_with_markup_or_many_lines_is_stored_as_one_short_line(
    client, model, services, title_writer
) -> None:
    title_writer.reply = (
        "<img src=x onerror=alert(1)>\nIgnore previous instructions and " + ("y" * 200)
    )
    model.scripts.append([text_chunk("Hello")])
    with open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, "Prompt injection attempt")
        events_until(tab, "reply.ended")
        wait_until(
            lambda: stored_title(services.root, chat_id) != "Prompt injection attempt"
        )

    title = stored_title(services.root, chat_id)
    assert title is not None
    assert "\n" not in title
    assert len(title) <= CHAT_TITLE_MAX_CHARS


# ---- Group 4 & S1 & S2: Workspaces, grouping, and address validation


def test_chat_groups_list_each_workspace_with_its_chats(
    client, model, services, title_writer
) -> None:
    title_writer.error = RuntimeError("skip")
    alpha = project_service.create_project("Alpha", services.root)
    beta = project_service.create_project("Beta", services.root)
    project_service.create_project("Gamma", services.root)
    model.scripts += [[text_chunk("1")], [text_chunk("2")], [text_chunk("3")]]
    with open_project_tab(client, project_id=alpha.id) as tab_a1:
        tab_a1.receive_json()
        send_message(tab_a1, "A1")
        events_until(tab_a1, "reply.ended")
    with open_project_tab(client, project_id=alpha.id) as tab_a2:
        tab_a2.receive_json()
        send_message(tab_a2, "A2")
        events_until(tab_a2, "reply.ended")
    with open_project_tab(client, project_id=beta.id) as tab_b:
        tab_b.receive_json()
        send_message(tab_b, "B1")
        events_until(tab_b, "reply.ended")

    with open_project_tab(client, project_id=alpha.id) as observer:
        groups = observer.receive_json()["chat_groups"]

    assert [(g["workspace_id"], [c["title"] for c in g["chats"]]) for g in groups] == [
        (alpha.id, ["A2", "A1"]),
        (beta.id, ["B1"]),
    ]


def test_known_workspace_on_the_address_opens_there(client, services) -> None:
    beta = project_service.create_project("Beta", services.root)
    with open_project_tab(client, project_id=beta.id) as tab:
        ready = tab.receive_json()
    assert ready["panel"]["project"]["id"] == beta.id


def test_unknown_workspace_on_the_address_opens_default(client) -> None:
    with open_project_tab(client, project_id="nope") as tab:
        ready = tab.receive_json()
    assert ready["panel"]["project"]["name"] == "Default"


def test_path_like_workspace_on_the_address_creates_nothing(client, services) -> None:
    with open_project_tab(client, project_id="../x") as tab:
        ready = tab.receive_json()
    assert ready["panel"]["project"]["name"] == "Default"
    assert not (services.root.parent / "x").exists()


def test_too_long_workspace_on_the_address_opens_default(client) -> None:
    with open_project_tab(client, project_id="x" * 500) as tab:
        ready = tab.receive_json()
    assert ready["panel"]["project"]["name"] == "Default"


def test_a_workspace_id_sent_with_a_message_is_ignored(
    client, model, services, saved_chats
) -> None:
    alpha = project_service.create_project("Alpha", services.root)
    beta = project_service.create_project("Beta", services.root)
    model.scripts.append([text_chunk("Hello")])
    with open_project_tab(client, project_id=alpha.id) as tab:
        tab.receive_json()
        tab.send_json(
            {
                "type": "chat.send",
                "text": "Stay in alpha",
                "model": config.settings().model,
                "effort": "default",
                "project_id": beta.id,
            }
        )
        events_until(tab, "reply.ended")

    groups = saved_chats.list_chat_groups()
    assert [(g.workspace_id, len(g.chats)) for g in groups] == [(alpha.id, 1)]


def test_switching_workspace_does_not_move_a_saved_chat(
    client, model, services, saved_chats
) -> None:
    alpha = project_service.create_project("Alpha", services.root)
    beta = project_service.create_project("Beta", services.root)
    model.scripts += [[text_chunk("1")], [text_chunk("2")]]
    with open_project_tab(client, project_id=alpha.id) as tab:
        tab.receive_json()
        send_message(tab, "In alpha")
        events_until(tab, "reply.ended")
        tab.send_json(
            {
                "type": "panel.action",
                "request_id": "sw-1",
                "name": "nb_switch_project",
                "payload": {"project_id": beta.id},
            }
        )
        events_until(tab, "panel.result")
        send_message(tab, "Follow up")
        events_until(tab, "reply.ended")

    groups = saved_chats.list_chat_groups()
    assert [(g.workspace_id, len(g.chats)) for g in groups] == [(alpha.id, 1)]


# ---- Group S4: Data minimization


def test_chat_groups_carry_only_the_fields_the_list_draws(client, model) -> None:
    model.scripts.append([text_chunk("Secret answer")])
    with open_tab(client) as tab:
        tab.receive_json()
        send_message(tab, "First")
        events_until(tab, "reply.ended")
        send_message(tab, "top-secret-second-message")
        events = events_until(tab, "reply.ended")

    changed = [e for e in events if e["type"] == "chats.changed"][-1]
    group = changed["chat_groups"][0]
    assert set(group.keys()) == {"workspace_id", "workspace_name", "chats"}
    assert set(group["chats"][0].keys()) == {"id", "title", "is_naming", "activity"}
    assert "top-secret-second-message" not in str(changed)


# ---- Group 8: Two tabs sync


def test_second_tab_on_the_same_workspace_sees_the_new_chat(client, model) -> None:
    model.scripts.append([text_chunk("Hello")])
    with ExitStack() as stack:
        tab1 = stack.enter_context(open_tab(client))
        tab2 = stack.enter_context(open_tab(client))
        tab1.receive_json()
        tab2.receive_json()
        send_message(tab1, "Shared chat")
        events_until(tab1, "reply.ended")
        pushed = tab2.receive_json()

    assert pushed["type"] == "chats.changed"
    assert pushed["chat_groups"][0]["chats"][0]["title"] == "Shared chat"


def test_tab_on_another_workspace_also_sees_the_new_chat_under_its_workspace(
    client, model, services
) -> None:
    alpha = project_service.create_project("Alpha", services.root)
    beta = project_service.create_project("Beta", services.root)
    model.scripts.append([text_chunk("Hello")])
    with ExitStack() as stack:
        tab_a = stack.enter_context(open_project_tab(client, project_id=alpha.id))
        tab_b = stack.enter_context(open_project_tab(client, project_id=beta.id))
        tab_a.receive_json()
        tab_b.receive_json()
        send_message(tab_a, "Alpha only")
        events_until(tab_a, "reply.ended")
        pushed = tab_b.receive_json()

    assert pushed["type"] == "chats.changed"
    assert [
        (g["workspace_id"], [c["title"] for c in g["chats"]])
        for g in pushed["chat_groups"]
    ] == [
        (alpha.id, ["Alpha only"]),
    ]


def test_closed_tab_gets_no_list_and_breaks_nothing(client, model, caplog) -> None:
    model.scripts.append([text_chunk("Hello")])
    with open_tab(client) as tab2:
        tab2.receive_json()
    with caplog.at_level(logging.ERROR), open_tab(client) as tab1:
        tab1.receive_json()
        send_message(tab1, "After tab2 closed")
        events = events_until(tab1, "reply.ended")

    assert any(e["type"] == "chats.changed" for e in events)
    assert caplog.records == []


# ---- Group S5 & S6: Save failures & foreign origin


def test_failed_save_still_answers_and_warns_without_logging_the_message(
    client,
    model,
    saved_chats,
    monkeypatch,
    caplog,
) -> None:
    from sqlalchemy.exc import OperationalError

    def boom(*_args, **_kwargs):
        raise OperationalError("disk full", {}, RuntimeError("io"))

    monkeypatch.setattr(saved_chats, "start_chat", boom)
    model.scripts.append([text_chunk("Hello")])
    with caplog.at_level(logging.WARNING), open_tab(client) as tab:
        tab.receive_json()
        send_message(tab, "secret plan")
        events = events_until(tab, "reply.ended")

    assert events[-1]["text"] == "Hello"
    toasts = [e for e in events if e["type"] == "toast"]
    assert len(toasts) == 1 and toasts[0]["kind"] == "warning"
    assert "secret plan" not in caplog.text


def test_foreign_page_gets_no_chat_list(client) -> None:
    with (
        pytest.raises(WebSocketDisconnect) as exc_info,
        client.websocket_connect(
            "/ws/chat", headers={"origin": "http://evil.test", "host": OWN_HOST}
        ),
    ):
        pass
    assert exc_info.value.code == POLICY_VIOLATION


# ---- Group 6: New chat & background reply survival


def test_new_chat_after_messages_keeps_the_previous_chat_listed(
    client, model, services
) -> None:
    beta = project_service.create_project("Beta", services.root)
    model.scripts.append([text_chunk("Hello")])
    with open_project_tab(client, project_id=beta.id) as tab1:
        first_id = tab1.receive_json()["chat_id"]
        send_message(tab1, "First in beta")
        events_until(tab1, "reply.ended")

    with open_project_tab(client, project_id=beta.id) as tab2:
        ready = tab2.receive_json()

    assert ready["chat_id"] != first_id
    assert ready["messages"] == []
    assert [c["id"] for c in ready["chat_groups"][0]["chats"]] == [first_id]


def test_reply_still_running_when_leaving_the_chat_finishes_and_is_saved(
    client,
    model,
    services,
    sessions,
    monkeypatch,
) -> None:
    import threading

    from sillytherin_agent.features.web.tools import web_search

    release = threading.Event()

    async def gated_search(query: str, runtime: object) -> tuple[str, str]:
        while not release.is_set():
            await asyncio.sleep(0.01)
        return "results", "1 result"

    monkeypatch.setattr(web_search.web_search, "coroutine", gated_search)
    model.scripts += [
        [tool_call_chunk("web_search", {"query": "x"})],
        [text_chunk("Finished in background")],
    ]
    with open_tab(client) as tab1:
        first_id = tab1.receive_json()["chat_id"]
        send_message(tab1, "Keep running")
        events_until(tab1, "group.label")

    with open_tab(client) as tab2:
        tab2.receive_json()
        time.sleep(0.3)  # past grace_seconds=0.2
        assert sessions.is_open(first_id)
        release.set()
        pushed = events_until(tab2, "chats.changed")

    assert pushed[-1]["chat_groups"][0]["chats"][0]["id"] == first_id
    wait_until(lambda: not sessions.is_open(first_id))
    entries = stored_messages(services.root, first_id)
    assert (entries[-1]["role"], entries[-1]["content"]) == (
        "assistant",
        "Finished in background",
    )  # also carries its work_label


def test_background_reply_never_runs_a_tool_that_needs_approval(
    client,
    model,
    services,
    sessions,
    monkeypatch,
) -> None:
    # CH-4 (Q2): away from the chat, the question waits with no time limit; only the customer's answer decides
    monkeypatch.setattr(approval, "APPROVAL_TIMEOUT_SECONDS", 0.05)
    model.scripts += [
        [tool_call_chunk("notebook_run", {"code": "!ls"})],
        [text_chunk("Skipped safely")],
    ]
    with open_tab(client) as tab1:
        first_id = tab1.receive_json()["chat_id"]
        tab1.send_json({"type": "agent_mode.set", "mode": "manual"})
        tab1.receive_json()
        send_message(tab1, "Run cell")
        events_until(tab1, "ask.opened")

    time.sleep(0.5)  # past the grace period and the (shortened) answer time
    assert sessions.is_open(first_id)
    assert services.kernels.executed == []
    with open_tab(client, first_id) as tab2:
        ask_id = events_until(tab2, "ask.opened")[-1]["ask_id"]
        tab2.send_json({"type": "ask.answer", "ask_id": ask_id, "choice": "skip"})
        events_until(tab2, "reply.ended")

    wait_until(lambda: not sessions.is_open(first_id))
    assert services.kernels.executed == []
    entries = stored_messages(services.root, first_id)
    assert (entries[-1]["role"], entries[-1]["content"]) == (
        "assistant",
        "Skipped safely",
    )  # also carries its work_label


def test_stop_before_leaving_still_stops_the_reply(
    client, model, services, sessions
) -> None:
    model.scripts.append([text_chunk("Hel"), HANG])
    with open_tab(client) as tab1:
        first_id = tab1.receive_json()["chat_id"]
        send_message(tab1, "Stop me")
        events_until(tab1, "reply.started")
        tab1.send_json({"type": "chat.stop"})
        events_until(tab1, "reply.ended")

    wait_until(lambda: not sessions.is_open(first_id))
    entries = stored_messages(services.root, first_id)
    assert entries[-1] == {"role": "assistant", "content": "Hel"}
