"""Deleting a saved chat from the history over the chat socket."""

import time

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from sillytherin_agent.db import engine as db
from sillytherin_agent.features.chat_history.repository import SqlSavedChats
from sillytherin_agent.features.projects import service as project_service
from sillytherin_agent.shared.clock import utc_now
from tests.fakes.app import events_until, open_tab, send_message
from tests.fakes.scripted_chat_model import text_chunk
from tests.features.chat_history.test_background_reply import (
    ask_to_run_and_leave,
    gate_searches,
    script_gated_search_then,
)
from tests.features.chat_history.test_reopen_chat import (
    NOT_FOUND_TOAST,
    open_saved_tab,
    seed_answered_chat,
)
from tests.features.chat_history.test_socket_flow import (
    open_project_tab,
    stored_messages,
    wait_until,
)

DELETE_FAILED_TOAST = {
    "type": "toast",
    "kind": "warning",
    "text": "Couldn't delete this chat. Try again.",
}


def chat_rows(tmp_path) -> dict[str, int]:
    """How many rows `chats` and `chat_messages` hold in the test database."""
    with db.database_for(tmp_path / "workspaces").connect() as connection:
        return {
            table: connection.execute(
                text(f"SELECT count(*) FROM {table}")
            ).scalar_one()
            for table in ("chats", "chat_messages")
        }


def other_data(root) -> dict[str, list]:
    """Every row of every table except the chats and their messages: workspaces, notebooks, datasets."""
    with db.database_for(root).connect() as connection:
        tables = (
            connection.execute(
                text(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                )
            )
            .scalars()
            .all()
        )
        return {
            table: [
                tuple(row)
                for row in connection.execute(text(f"SELECT * FROM {table}")).all()
            ]
            for table in tables
            if table not in ("chats", "chat_messages")
        }


def two_workspaces(services, saved_chats):
    """Workspace alpha with chats k1 and k2, workspace beta with chat m1."""
    alpha = project_service.create_project("Alpha", services.root)
    beta = project_service.create_project("Beta", services.root)
    for workspace, chat_id in ((alpha, "k1"), (alpha, "k2"), (beta, "m1")):
        seed_answered_chat(saved_chats, workspace.id, chat_id)
    return alpha, beta


def delete(tab, chat_id: str, workspace_id: str) -> None:
    tab.send_json(
        {"type": "chat.delete", "chat_id": chat_id, "workspace_id": workspace_id}
    )


def listed(frame: dict) -> set[str]:
    return {chat["id"] for group in frame["chat_groups"] for chat in group["chats"]}


def list_without(tab, chat_id: str) -> dict:
    """The first list pushed to this tab that no longer has the chat (earlier pushes may still show it)."""
    for _ in range(20):
        changed = events_until(tab, "chats.changed")[-1]
        if chat_id not in listed(changed):
            return changed
    raise AssertionError(f"{chat_id} stayed in the list")


def pending_types(tab) -> list[str]:
    """What else the tab was sent: everything up to the answer to a probe that no prompt has."""
    tab.send_json({"type": "ask.answer", "ask_id": "probe", "choice": "run"})
    types = []
    while True:
        event = tab.receive_json()
        if event["type"] == "error" and event["code"] == "UNKNOWN_ASK":
            return types
        types.append(event["type"])


def replying_in(client, model, monkeypatch, workspace_id: str, chat_id: str):
    """Open `chat_id` in a tab and start a reply that waits in a search until the returned event is set."""
    release = gate_searches(monkeypatch)
    script_gated_search_then(model, text_chunk("Finished"))
    tab = open_saved_tab(client, chat_id, workspace_id)
    return release, tab


# ---- chat.delete over the socket
# Baseline: workspace alpha has saved chats k1 and k2, beta has m1, and a tab is open on k2


def test_confirmed_delete_removes_the_chat_from_the_list(
    client, services, saved_chats
) -> None:
    alpha, _beta = two_workspaces(services, saved_chats)
    with open_saved_tab(client, "k2", alpha.id) as tab:
        events_until(tab, "session.ready")

        delete(tab, "k1", alpha.id)  # act
        changed = events_until(tab, "chats.changed")[-1]

    assert listed(changed) == {"k2", "m1"}


def test_deleted_chat_is_gone_after_reload_and_restart(
    client, services, saved_chats, tmp_path
) -> None:
    alpha, _beta = two_workspaces(services, saved_chats)
    with open_saved_tab(client, "k2", alpha.id) as tab:
        events_until(tab, "session.ready")
        delete(tab, "k1", alpha.id)
        events_until(tab, "chats.changed")

    with open_tab(client) as reloaded:  # a reload: a new tab asks for the list
        ready = events_until(reloaded, "session.ready")[-1]
    with open_saved_tab(client, "k1", alpha.id) as reopened:
        toast = reopened.receive_json()
    after_restart = SqlSavedChats(
        services.root, utc_now
    ).list_chat_groups()  # what a restarted app reads
    assert "k1" not in listed(ready)
    assert toast == NOT_FOUND_TOAST
    assert "k1" not in {chat.id for group in after_restart for chat in group.chats}
    assert chat_rows(tmp_path) == {
        "chats": 2,
        "chat_messages": 8,
    }  # k2 and m1, four messages each


def test_deleting_the_open_chat_tells_that_tab_by_you(
    client, services, saved_chats
) -> None:
    alpha, _beta = two_workspaces(services, saved_chats)
    with open_saved_tab(client, "k2", alpha.id) as tab:
        events_until(tab, "session.ready")

        delete(tab, "k2", alpha.id)
        events = events_until(tab, "chat.deleted")

    assert events[-1] == {"type": "chat.deleted", "chat_id": "k2", "by_you": True}
    assert listed(events[-2]) == {
        "k1",
        "m1",
    }  # the list reached this tab before the chat was let go


def test_chat_of_another_workspace_can_be_deleted(
    client, services, saved_chats
) -> None:
    alpha, beta = two_workspaces(services, saved_chats)
    with open_saved_tab(client, "k2", alpha.id) as tab:
        events_until(tab, "session.ready")

        delete(tab, "m1", beta.id)  # act: a row of another group
        changed = events_until(tab, "chats.changed")[-1]
        others = pending_types(tab)

    assert listed(changed) == {"k1", "k2"}
    assert others == []  # no chat.deleted for this tab


def test_wrong_workspace_for_the_chat_deletes_nothing(
    client, services, saved_chats, tmp_path
) -> None:
    alpha, beta = two_workspaces(services, saved_chats)
    before = chat_rows(tmp_path)
    with open_saved_tab(client, "k2", alpha.id) as tab:
        events_until(tab, "session.ready")

        delete(tab, "m1", alpha.id)  # changed: m1 belongs to beta
        changed = events_until(tab, "chats.changed")[-1]
        others = pending_types(tab)
    with open_saved_tab(client, "m1", beta.id) as reopened:
        reopened_first = reopened.receive_json()

    assert listed(changed) == {"k1", "k2", "m1"}
    assert others == []
    assert reopened_first["type"] == "session.ready"
    assert chat_rows(tmp_path) == before


def test_delete_of_an_unknown_or_already_deleted_chat_is_not_an_error(
    client, services, saved_chats
) -> None:
    alpha, _beta = two_workspaces(services, saved_chats)
    with open_saved_tab(client, "k2", alpha.id) as tab:
        events_until(tab, "session.ready")
        replies = []
        for chat_id in (
            "k1",
            "k1",
            "zzz",
        ):  # changed: the second k1 is already gone, zzz never existed
            delete(tab, chat_id, alpha.id)
            replies.append(events_until(tab, "chats.changed"))

    assert all(
        [e["type"] for e in events] == ["chats.changed"] for events in replies
    )  # no error or toast
    assert all(listed(events[-1]) == {"k2", "m1"} for events in replies)


def test_delete_of_a_new_unsaved_chat_does_nothing(
    client, model, services, saved_chats, tmp_path
) -> None:
    alpha, _beta = two_workspaces(services, saved_chats)
    before = chat_rows(tmp_path)
    model.scripts.append([text_chunk("Hello")])
    with open_project_tab(client, alpha.id) as tab:
        ready = tab.receive_json()

        delete(
            tab, ready["chat_id"], alpha.id
        )  # changed: a chat with no message yet, so no row
        changed = events_until(tab, "chats.changed")[-1]
        others = pending_types(tab)
        send_message(tab, "Still works")
        events_until(tab, "reply.ended")

    assert listed(changed) == {"k1", "k2", "m1"}
    assert others == []
    assert (
        chat_rows(tmp_path)["chats"] == before["chats"] + 1
    )  # only the message just sent added a chat


BAD_FRAMES = {
    "no chat_id": {"type": "chat.delete", "workspace_id": "w"},
    "no workspace_id": {"type": "chat.delete", "chat_id": "k1"},
    "empty chat_id": {"type": "chat.delete", "chat_id": "", "workspace_id": "w"},
    "65-character chat_id": {
        "type": "chat.delete",
        "chat_id": "x" * 65,
        "workspace_id": "w",
    },
    "chat_id is a number": {"type": "chat.delete", "chat_id": 123, "workspace_id": "w"},
}


@pytest.mark.parametrize("frame", list(BAD_FRAMES))
def test_invalid_delete_frame_is_refused_and_nothing_is_deleted(
    client, services, saved_chats, tmp_path, frame: str
) -> None:
    alpha, _beta = two_workspaces(services, saved_chats)
    before = chat_rows(tmp_path)
    with open_saved_tab(client, "k2", alpha.id) as tab:
        events_until(tab, "session.ready")

        tab.send_json(
            {
                **BAD_FRAMES[frame],
                **(
                    {"workspace_id": alpha.id}
                    if "workspace_id" in BAD_FRAMES[frame]
                    else {}
                ),
            }
        )  # changed: the frame named by `frame`
        refused = tab.receive_json()

    assert refused["type"] == "error" and refused["code"] == "BAD_EVENT"
    assert chat_rows(tmp_path) == before


def test_failed_delete_keeps_the_chat_and_says_so(
    client, services, saved_chats, tmp_path, monkeypatch
) -> None:
    alpha, _beta = two_workspaces(services, saved_chats)
    before = chat_rows(tmp_path)

    def locked(self, workspace_id: str, chat_id: str) -> bool:
        raise OperationalError("DELETE", {}, Exception("database is locked"))

    monkeypatch.setattr(
        SqlSavedChats, "delete_chat", locked
    )  # changed: the store fails
    with open_saved_tab(client, "k2", alpha.id) as tab:
        events_until(tab, "session.ready")
        delete(tab, "k1", alpha.id)
        toast = events_until(tab, "toast")[-1]
    with open_saved_tab(client, "k1", alpha.id) as reopened:
        reopened_first = reopened.receive_json()

    assert toast == DELETE_FAILED_TOAST
    assert reopened_first["type"] == "session.ready"
    assert chat_rows(tmp_path) == before


# ---- deleting a chat that is replying
# Baseline: a reply is running in k1 (waiting in a search), tab T1 is attached to k1, tab T2 is on another chat


def test_deleting_a_replying_chat_stops_the_reply_and_removes_it(
    client, model, services, sessions, saved_chats, tmp_path, monkeypatch
) -> None:
    alpha, _beta = two_workspaces(services, saved_chats)
    release, t1_tab = replying_in(client, model, monkeypatch, alpha.id, "k1")
    with t1_tab as t1, open_saved_tab(client, "k2", alpha.id) as t2:
        events_until(t1, "session.ready")
        events_until(t2, "session.ready")
        send_message(t1, "Keep running")
        events_until(t1, "group.label")
        turn = sessions._chats["k1"].turn

        delete(t2, "k1", alpha.id)  # act
        changed = list_without(t2, "k1")
        wait_until(lambda: not sessions.is_open("k1"))
        release.set()

    assert turn.done()
    assert "k1" not in listed(changed)
    assert stored_messages(services.root, "k1") == []


def test_tab_showing_the_deleted_chat_is_told_it_was_not_by_it(
    client, model, services, sessions, saved_chats, monkeypatch
) -> None:
    alpha, _beta = two_workspaces(services, saved_chats)
    release, t1_tab = replying_in(client, model, monkeypatch, alpha.id, "k1")
    with t1_tab as t1, open_saved_tab(client, "k2", alpha.id) as t2:
        events_until(t1, "session.ready")
        events_until(t2, "session.ready")
        send_message(t1, "Keep running")
        events_until(t1, "group.label")

        delete(t2, "k1", alpha.id)
        told = events_until(t1, "chat.deleted")[-1]
        release.set()

    assert told == {"type": "chat.deleted", "chat_id": "k1", "by_you": False}


def test_no_answer_for_a_deleted_chat_appears_later(
    client, model, services, sessions, saved_chats, tmp_path, monkeypatch
) -> None:
    alpha, _beta = two_workspaces(services, saved_chats)
    release, t1_tab = replying_in(client, model, monkeypatch, alpha.id, "k1")
    with t1_tab as t1, open_saved_tab(client, "k2", alpha.id) as t2:
        events_until(t1, "session.ready")
        events_until(t2, "session.ready")
        send_message(t1, "Keep running")
        events_until(t1, "group.label")
        delete(t2, "k1", alpha.id)
        events_until(t1, "chat.deleted")
        release.set()  # changed: the model could now finish
        time.sleep(0.4)

        leftovers = pending_types(t2)

    assert "toast" not in leftovers  # no "couldn't be saved" warning
    assert stored_messages(services.root, "k1") == []
    assert chat_rows(tmp_path)["chats"] == 2  # k2 and m1


def test_pending_question_is_never_answered_when_its_chat_is_deleted(
    client, model, services, sessions, saved_chats, tmp_path
) -> None:
    alpha, _beta = two_workspaces(services, saved_chats)
    chat_id, workspace_id, _ask_id = ask_to_run_and_leave(
        client, model
    )  # changed: the reply waits on a Run card
    with open_saved_tab(client, "k2", alpha.id) as t2:
        events_until(t2, "session.ready")

        delete(t2, chat_id, workspace_id)
        events_until(t2, "chats.changed")
        wait_until(lambda: not sessions.is_open(chat_id))
        time.sleep(0.2)

    with open_saved_tab(client, chat_id, workspace_id) as gone:
        assert gone.receive_json() == NOT_FOUND_TOAST
    assert services.kernels.executed == []


def test_title_writer_finishing_after_delete_does_not_bring_the_chat_back(
    client, model, services, sessions, title_writer, tmp_path
) -> None:
    title_writer.hang = (
        True  # changed: the title of the new chat is still being written
    )
    model.scripts.append([text_chunk("Hello")])
    with open_tab(client) as author:
        ready = author.receive_json()
        chat_id, workspace_id = ready["chat_id"], ready["panel"]["project"]["id"]
        send_message(author, "A new question")
        events_until(author, "reply.ended")
        with open_tab(client) as t2:
            t2.receive_json()

            delete(t2, chat_id, workspace_id)
            changed = events_until(t2, "chats.changed")[-1]
            wait_until(lambda: not sessions.is_open(chat_id))
            time.sleep(0.2)
            leftovers = pending_types(t2)

    assert chat_id not in listed(changed)
    assert "error" not in leftovers
    assert chat_rows(tmp_path)["chats"] == 0


# ---- nothing else changes, and the other tab
# Baseline: alpha has chats k1, k2; beta has m1


def test_delete_leaves_other_chats_notebook_and_datasets_untouched(
    client, services, saved_chats
) -> None:
    alpha, _beta = two_workspaces(services, saved_chats)
    chats_before = {
        chat_id: saved_chats.load_chat(workspace_id, chat_id)
        for chat_id, workspace_id in (("k2", alpha.id), ("m1", _beta.id))
    }
    data_before = other_data(services.root)
    with open_saved_tab(client, "k2", alpha.id) as tab:
        events_until(tab, "session.ready")

        delete(tab, "k1", alpha.id)
        events_until(tab, "chats.changed")

    assert saved_chats.load_chat(alpha.id, "k2") == chats_before["k2"]
    assert saved_chats.load_chat(_beta.id, "m1") == chats_before["m1"]
    assert other_data(services.root) == data_before


def test_other_tab_on_the_deleted_chat_gets_chat_deleted(
    client, services, sessions, saved_chats
) -> None:
    alpha, _beta = two_workspaces(services, saved_chats)
    with (
        open_saved_tab(client, "k1", alpha.id) as t1,
        open_saved_tab(client, "k2", alpha.id) as t2,
    ):
        events_until(t1, "session.ready")
        events_until(t2, "session.ready")

        delete(t2, "k1", alpha.id)
        told = events_until(t1, "chat.deleted")[-1]
        events_until(t2, "chats.changed")

    assert told == {"type": "chat.deleted", "chat_id": "k1", "by_you": False}
    assert not sessions.is_open("k1")
    assert sessions.is_open("k2")


def test_message_sent_to_the_deleted_chat_after_delete_is_ignored(
    client, model, services, sessions, saved_chats, tmp_path
) -> None:
    alpha, _beta = two_workspaces(services, saved_chats)
    model.scripts.append([text_chunk("Should never be written")])
    with (
        open_saved_tab(client, "k1", alpha.id) as t1,
        open_saved_tab(client, "k2", alpha.id) as t2,
    ):
        events_until(t1, "session.ready")
        events_until(t2, "session.ready")
        delete(t2, "k1", alpha.id)
        events_until(t1, "chat.deleted")

        send_message(t1, "Anybody there?")  # changed: a message to the deleted chat
        time.sleep(0.3)  # the server ends that socket without handling the frame

    assert not sessions.is_open("k1")
    assert chat_rows(tmp_path)["chats"] == 2
    assert model.scripts  # the model was never asked


# ---- hostile input
# Baseline: negatives only; chats k1 and k2 in alpha


@pytest.mark.parametrize("field", ["chat_id", "workspace_id"])
def test_delete_ids_with_sql_text_change_nothing(
    client, services, saved_chats, tmp_path, field: str
) -> None:
    alpha, _beta = two_workspaces(services, saved_chats)
    before = chat_rows(tmp_path)
    frame = {"type": "chat.delete", "chat_id": "k1", "workspace_id": alpha.id}
    frame[field] = "k1'; DROP TABLE chats;--"  # changed: SQL text in one field
    with open_saved_tab(client, "k2", alpha.id) as tab:
        events_until(tab, "session.ready")

        tab.send_json(frame)
        replies = events_until(tab, "chats.changed")

    assert [e["type"] for e in replies] == ["chats.changed"]
    assert chat_rows(tmp_path) == before


def test_delete_with_an_unknown_workspace_changes_nothing(
    client, services, saved_chats, tmp_path
) -> None:
    alpha, _beta = two_workspaces(services, saved_chats)
    before = chat_rows(tmp_path)
    with open_saved_tab(client, "k2", alpha.id) as tab:
        events_until(tab, "session.ready")

        delete(tab, "k1", "nope")  # changed: a workspace that does not exist
        changed = events_until(tab, "chats.changed")[-1]
    with open_saved_tab(client, "k1", alpha.id) as reopened:
        reopened_first = reopened.receive_json()

    assert listed(changed) == {"k1", "k2", "m1"}
    assert reopened_first["type"] == "session.ready"
    assert chat_rows(tmp_path) == before
