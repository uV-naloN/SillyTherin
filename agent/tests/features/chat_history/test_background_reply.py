"""CH-4: a reply finishes when the customer switches chats; the list shows which chat is busy.

Plan: docs/plans/CH-4-finish-reply-when-switching-chats-plan.md
"""

import asyncio
import json
import threading
import time

from sillytherin_agent.agent import tool_kit as approval
from sillytherin_agent.features.projects import service as project_service
from tests.fakes.app import (
    events_until,
    open_tab,
    receive_skipping_chat_list,
    send_message,
)
from tests.fakes.scripted_chat_model import HANG, text_chunk, tool_call_chunk
from tests.features.chat_history.test_reopen_chat import (
    NOT_FOUND_TOAST,
    open_saved_tab,
    seed_answered_chat,
)
from tests.features.chat_history.test_socket_flow import stored_messages, wait_until


def gate_searches(monkeypatch, free_calls: int = 0) -> threading.Event:
    """Make web_search wait until the returned event is set, after `free_calls` searches that answer at once."""
    from sillytherin_agent.features.web.tools import web_search

    release = threading.Event()
    calls: list[str] = []

    async def search(query: str, runtime: object) -> tuple[str, str]:
        calls.append(query)
        if len(calls) > free_calls:
            while not release.is_set():
                await asyncio.sleep(0.01)
        return "results for the model", f"found {query}"

    monkeypatch.setattr(web_search.web_search, "coroutine", search)
    return release


def script_part_one_then_search(model, *, ending: str = " and two") -> None:
    """Round 1: a search that answers at once. Round 2: "Part one", then a second search (the gated one). Round 3: the ending."""
    model.scripts += [
        [tool_call_chunk("web_search", {"query": "one"}, "call-1")],
        [
            text_chunk("Part one"),
            tool_call_chunk("web_search", {"query": "two"}, "call-2"),
        ],
        [text_chunk(ending)],
    ]


def script_gated_search_then(model, *rest: object) -> None:
    model.scripts += [[tool_call_chunk("web_search", {"query": "x"})], list(rest)]


def activity_of(frame: dict, chat_id: str) -> str | None:
    return next(
        (
            c["activity"]
            for g in frame["chat_groups"]
            for c in g["chats"]
            if c["id"] == chat_id
        ),
        None,
    )


def activities_until(tab, chat_id: str, stop_at: str, limit: int = 40) -> list[str]:
    """The activities this tab is told about for `chat_id`, in order, up to and including the first `stop_at`."""
    seen: list[str] = []
    for _ in range(limit):
        activity = activity_of(events_until(tab, "chats.changed")[-1], chat_id)
        if activity is None:
            continue
        seen.append(activity)
        if activity == stop_at:
            return seen
    raise AssertionError(f"never {stop_at}: {seen}")


def ready_of(tab) -> dict:
    return events_until(tab, "session.ready")[-1]


def start_reply_and_leave(
    client, first_message: str = "Keep running"
) -> tuple[str, str]:
    """Send a message in a new chat, wait until its first step is shown, then leave (the tab closes). Returns (chat_id, workspace_id)."""
    with open_tab(client) as tab:
        ready = tab.receive_json()
        send_message(tab, first_message)
        events_until(tab, "group.label")
    return ready["chat_id"], ready["panel"]["project"]["id"]


def settle(seconds: float = 0.4) -> None:
    time.sleep(seconds)  # past the reconnect grace period of the test app (0.2 s)


# ---- Group 1 — Switching never stops the reply (AC1, AC2, AC8) · API
# Baseline: workspace alpha; chat A replies with a gated tool; the user opens another chat


def test_should_keep_reply_running_when_another_chat_is_opened(
    client, model, services, sessions, saved_chats, monkeypatch
) -> None:
    release = gate_searches(monkeypatch)
    script_gated_search_then(model, text_chunk("Finished in background"))
    chat_id, workspace_id = start_reply_and_leave(client)
    seed_answered_chat(saved_chats, workspace_id, "b1")

    with open_saved_tab(client, "b1", workspace_id) as tab_b:  # changed: click chat B
        ready_of(tab_b)
        settle()
        assert sessions.is_open(
            chat_id
        )  # not dropped, though its socket is gone and the grace period has passed
        release.set()
        wait_until(lambda: not sessions.is_open(chat_id))

    entries = stored_messages(services.root, chat_id)
    assert (entries[-1]["role"], entries[-1]["content"]) == (
        "assistant",
        "Finished in background",
    )


def test_should_keep_reply_running_when_new_chat_starts(
    client, model, services, sessions, monkeypatch
) -> None:
    release = gate_searches(monkeypatch)
    script_gated_search_then(model, text_chunk("Finished in background"))
    chat_id, _workspace = start_reply_and_leave(client)

    with open_tab(client) as new_chat:  # changed: New chat
        other_id = new_chat.receive_json()["chat_id"]
        settle()
        assert sessions.is_open(chat_id)
        release.set()
        wait_until(lambda: not sessions.is_open(chat_id))

    assert other_id != chat_id
    assert (
        stored_messages(services.root, chat_id)[-1]["content"]
        == "Finished in background"
    )


def test_should_show_complete_answer_with_steps_when_returning_after_finish(
    client, model, services, sessions, monkeypatch
) -> None:
    sessions.grace_seconds = 5  # the chat is still in memory when the customer returns
    release = gate_searches(monkeypatch)
    script_gated_search_then(model, text_chunk("Complete answer"))
    with open_tab(client) as tab:
        ready = tab.receive_json()
        chat_id, workspace_id = ready["chat_id"], ready["panel"]["project"]["id"]
        send_message(tab, "Question")
        events_until(tab, "group.label")
        release.set()
        events = events_until(tab, "reply.ended")
    live_step = next(e for e in events if e["type"] == "step.done")
    assert sessions.is_open(chat_id)

    with open_saved_tab(
        client, chat_id, workspace_id
    ) as returned:  # changed: back to A, finished
        reply = ready_of(returned)["messages"][1]

    assert reply["text"] == "Complete answer"
    assert reply["group"]["steps"] == [
        {"title": live_step["title"], "output": live_step["output"]}
    ]


def test_should_show_complete_answer_when_returning_after_chat_left_memory(
    client, model, services, sessions, monkeypatch
) -> None:
    release = gate_searches(monkeypatch)
    script_gated_search_then(model, text_chunk("Complete answer"))
    chat_id, workspace_id = start_reply_and_leave(client)
    release.set()
    settle()
    wait_until(lambda: not sessions.is_open(chat_id))  # changed: A left memory

    with open_saved_tab(client, chat_id, workspace_id) as returned:
        reply = ready_of(returned)["messages"][1]

    assert reply["text"] == "Complete answer"
    assert [step["output"] for step in reply["group"]["steps"]] == ["found x"]


def test_should_still_stop_reply_when_stop_is_sent_before_leaving(
    client, model, services, sessions
) -> None:
    model.scripts.append([text_chunk("Hel"), HANG])
    with open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab, "Stop me")
        events_until(tab, "reply.started")
        tab.send_json({"type": "chat.stop"})  # changed: Stop before leaving
        events_until(tab, "reply.ended")

    wait_until(lambda: not sessions.is_open(chat_id))
    assert stored_messages(services.root, chat_id)[-1] == {
        "role": "assistant",
        "content": "Hel",
    }


def test_should_refuse_second_message_in_replying_chat_after_returning(
    client, model, services, sessions, monkeypatch
) -> None:
    release = gate_searches(monkeypatch)
    script_gated_search_then(model, text_chunk("Done"))
    chat_id, workspace_id = start_reply_and_leave(client)

    with open_saved_tab(client, chat_id, workspace_id) as returned:
        ready_of(returned)
        send_message(
            returned, "Another message"
        )  # changed: send while the reply still runs
        refused = events_until(returned, "error")[-1]
        release.set()
        events_until(returned, "reply.ended")

    assert refused["code"] == "BUSY"
    assert [
        e["content"]
        for e in stored_messages(services.root, chat_id)
        if e["role"] == "user"
    ] == ["Keep running"]


# ---- Group 2 — Return while it is still running (AC3) · API
# Baseline: A replies "Part one" and then waits in a second search; the user leaves and returns


def reply_in_progress(
    client, model, monkeypatch
) -> tuple[threading.Event, str, str, str]:
    """Start the baseline reply and leave it waiting. Returns (release, chat_id, workspace_id, message_id)."""
    release = gate_searches(monkeypatch, free_calls=1)
    script_part_one_then_search(model)
    with open_tab(client) as tab:
        ready = tab.receive_json()
        send_message(tab, "Tell me")
        delta = events_until(tab, "reply.delta")[-1]
        events_until(tab, "group.label")  # the second search has started
    return (
        release,
        ready["chat_id"],
        ready["panel"]["project"]["id"],
        delta["message_id"],
    )


def test_should_send_answer_so_far_in_session_ready(
    client, model, services, sessions, monkeypatch
) -> None:
    release, chat_id, workspace_id, message_id = reply_in_progress(
        client, model, monkeypatch
    )

    with open_saved_tab(
        client, chat_id, workspace_id
    ) as returned:  # changed: back in the middle of the reply
        running = ready_of(returned)["running_reply"]
        release.set()
        events_until(returned, "reply.ended")

    assert running["message_id"] == message_id
    assert running["text"] == "Part one"
    assert running["group"]["steps"] == [
        {"title": running["group"]["steps"][0]["title"], "output": "found one"}
    ]
    assert running["group"]["label"]  # what is happening now


def test_should_continue_the_same_answer_after_returning(
    client, model, services, sessions, monkeypatch
) -> None:
    release, chat_id, workspace_id, message_id = reply_in_progress(
        client, model, monkeypatch
    )

    with open_saved_tab(client, chat_id, workspace_id) as returned:
        running = ready_of(returned)["running_reply"]
        release.set()
        later = events_until(returned, "reply.ended")  # changed: the model writes more

    deltas = [e for e in later if e["type"] == "reply.delta"]
    assert {e["message_id"] for e in later if "message_id" in e} == {message_id}
    assert (
        running["text"] + "".join(e["text"] for e in deltas)
        == later[-1]["text"]
        == "Part one and two"
    )
    wait_until(
        lambda: (
            stored_messages(services.root, chat_id)[-1]["content"] == "Part one and two"
        )
    )


def test_should_survive_switching_back_and_forth(
    client, model, services, sessions, monkeypatch
) -> None:
    release, chat_id, workspace_id, message_id = reply_in_progress(
        client, model, monkeypatch
    )
    with open_tab(client) as other:  # changed: A to B to A to B to A
        other.receive_json()
        with open_saved_tab(client, chat_id, workspace_id) as again:
            assert ready_of(again)["running_reply"]["text"] == "Part one"
    with open_tab(client) as other:
        other.receive_json()
        with open_saved_tab(client, chat_id, workspace_id) as last:
            running = ready_of(last)["running_reply"]
            release.set()
            later = events_until(last, "reply.ended")

    assert running["message_id"] == message_id
    assert (
        running["text"]
        + "".join(e["text"] for e in later if e["type"] == "reply.delta")
        == "Part one and two"
    )
    assert [e["type"] for e in later].count("reply.ended") == 1


def test_should_send_no_running_reply_when_chat_is_idle(
    client, model, services, sessions
) -> None:
    sessions.grace_seconds = 5
    model.scripts.append([text_chunk("Done")])
    with open_tab(client) as tab:
        ready = tab.receive_json()
        send_message(tab, "Quick one")
        events_until(tab, "reply.ended")

    with open_saved_tab(
        client, ready["chat_id"], ready["panel"]["project"]["id"]
    ) as returned:  # changed: A already finished
        assert ready_of(returned).get("running_reply") is None


def test_should_not_lose_text_written_while_the_ready_frame_is_built(
    client, model, services, sessions, monkeypatch
) -> None:
    release, chat_id, workspace_id, _message_id = reply_in_progress(
        client, model, monkeypatch
    )
    real_open_chat = services.actions.open_chat

    async def slow_open_chat(binding):
        await asyncio.sleep(
            0.3
        )  # the ready frame is still being built while the reply goes on
        return await real_open_chat(binding)

    monkeypatch.setattr(services.actions, "open_chat", slow_open_chat)
    with open_saved_tab(client, chat_id, workspace_id) as returned:
        release.set()  # changed: the reply writes more while the page is arriving
        frames = events_until(returned, "session.ready")
        running = frames[-1].get("running_reply")
        after = [] if running is None else events_until(returned, "reply.ended")

    full = (
        frames[-1]["messages"][-1]["text"]
        if running is None
        else running["text"]
        + "".join(e["text"] for e in after if e["type"] == "reply.delta")
    )
    assert full == "Part one and two", running


# ---- Group 3 — Marker in the list (AC4) · API
# Baseline: A is replying, the user is in B (a watcher tab shows the list)


def test_should_push_replying_marker_when_reply_starts(
    client, model, services, sessions, monkeypatch
) -> None:
    release = gate_searches(monkeypatch)
    script_gated_search_then(model, text_chunk("Done"))
    with open_tab(client) as watcher:
        watcher.receive_json()
        time.sleep(0.05)
        chat_id, _workspace = start_reply_and_leave(client)
        seen = activities_until(watcher, chat_id, "replying")
        release.set()
        activities_until(watcher, chat_id, "idle")

    assert seen[-1] == "replying"


def test_should_clear_marker_when_reply_finishes(
    client, model, services, sessions, monkeypatch
) -> None:
    release = gate_searches(monkeypatch)
    script_gated_search_then(model, text_chunk("Done"))
    with open_tab(client) as watcher:
        watcher.receive_json()
        time.sleep(0.05)
        chat_id, _workspace = start_reply_and_leave(client)
        activities_until(watcher, chat_id, "replying")
        release.set()  # changed: the reply ends
        seen = activities_until(watcher, chat_id, "idle")

    assert seen[-1] == "idle"


def test_should_show_marker_after_reconnect(
    client, model, services, sessions, monkeypatch
) -> None:
    release = gate_searches(monkeypatch)
    script_gated_search_then(model, text_chunk("Done"))
    chat_id, _workspace = start_reply_and_leave(client)

    with open_tab(client) as reconnected:  # changed: a new socket opens
        ready = reconnected.receive_json()
        release.set()

    assert activity_of(ready, chat_id) == "replying"


def test_should_clear_marker_when_reply_fails(
    client, model, services, sessions, monkeypatch
) -> None:
    release = gate_searches(monkeypatch)
    script_gated_search_then(model, RuntimeError("boom"))  # changed: the model fails
    with open_tab(client) as watcher:
        watcher.receive_json()
        time.sleep(0.05)
        chat_id, _workspace = start_reply_and_leave(client)
        activities_until(watcher, chat_id, "replying")
        release.set()
        seen = activities_until(watcher, chat_id, "idle")

    assert seen[-1] == "idle"


def test_should_clear_marker_when_reply_is_stopped(
    client, model, services, sessions
) -> None:
    model.scripts.append([text_chunk("Hel"), HANG])
    with open_tab(client) as watcher:
        watcher.receive_json()
        time.sleep(0.05)
        with open_tab(client) as tab:
            chat_id = tab.receive_json()["chat_id"]
            send_message(tab, "Stop me")
            events_until(tab, "reply.started")
            activities_until(watcher, chat_id, "replying")
            tab.send_json({"type": "chat.stop"})  # changed: the user stops it
            events_until(tab, "reply.ended")
        seen = activities_until(watcher, chat_id, "idle")

    assert seen[-1] == "idle"


def test_should_mark_nothing_for_chats_that_never_replied(
    client, services, saved_chats
) -> None:
    alpha = project_service.create_project("Alpha", services.root)
    seed_answered_chat(saved_chats, alpha.id, "c1")
    seed_answered_chat(saved_chats, alpha.id, "c2")

    with open_tab(client) as tab:
        ready = tab.receive_json()

    chats = [c for g in ready["chat_groups"] for c in g["chats"]]
    assert {c["id"] for c in chats} >= {"c1", "c2"}
    assert {c["activity"] for c in chats} == {"idle"}


# ---- Group 4 — Questions while away (AC5) · API
# Baseline: manual mode; A's tool asks Run / Skip while the user is in B


def ask_to_run_and_leave(
    client, model, *, ending: str = "Done"
) -> tuple[str, str, str]:
    """Start a reply that asks to run risky code, then leave. Returns (chat_id, workspace_id, ask_id)."""
    model.scripts += [
        [tool_call_chunk("notebook_run", {"code": "!ls"})],
        [text_chunk(ending)],
    ]
    with open_tab(client) as tab:
        ready = tab.receive_json()
        tab.send_json({"type": "agent_mode.set", "mode": "manual"})
        tab.receive_json()
        send_message(tab, "Run cell")
        ask_id = events_until(tab, "ask.opened")[-1]["ask_id"]
    return ready["chat_id"], ready["panel"]["project"]["id"], ask_id


def answer(tab, ask_id: str, choice: str) -> None:
    tab.send_json({"type": "ask.answer", "ask_id": ask_id, "choice": choice})


def test_should_mark_waiting_when_a_card_opens_in_a_chat_not_in_view(
    client, model, services, sessions
) -> None:
    with open_tab(client) as watcher:
        watcher.receive_json()
        time.sleep(0.05)
        chat_id, _workspace, _ask = ask_to_run_and_leave(client, model)
        seen = activities_until(watcher, chat_id, "waiting")

    assert seen[-1] == "waiting"
    assert services.kernels.executed == []


def test_should_show_the_same_card_when_returning(
    client, model, services, sessions
) -> None:
    chat_id, workspace_id, ask_id = ask_to_run_and_leave(client, model)

    with open_saved_tab(
        client, chat_id, workspace_id
    ) as returned:  # changed: back to A
        frames = events_until(returned, "ask.opened")
        answer(returned, ask_id, "skip")
        events_until(returned, "reply.ended")

    assert frames[0]["type"] == "session.ready"
    assert frames[-1]["ask_id"] == ask_id


def test_should_run_the_tool_after_the_customer_answers_run(
    client, model, services, sessions
) -> None:
    with open_tab(client) as watcher:
        watcher.receive_json()
        time.sleep(0.05)
        chat_id, workspace_id, ask_id = ask_to_run_and_leave(client, model)
        activities_until(watcher, chat_id, "waiting")
        assert services.kernels.executed == []
        with open_saved_tab(client, chat_id, workspace_id) as returned:
            events_until(returned, "ask.opened")
            answer(returned, ask_id, "run")  # changed: Run
            events_until(returned, "reply.ended")
        seen = activities_until(watcher, chat_id, "idle")

    assert services.kernels.executed == ["!ls"]
    assert seen[-1] == "idle"


def test_should_keep_waiting_with_no_time_limit_while_away(
    client, model, services, sessions, monkeypatch
) -> None:
    monkeypatch.setattr(approval, "APPROVAL_TIMEOUT_SECONDS", 0.1)
    chat_id, workspace_id, ask_id = ask_to_run_and_leave(client, model)

    time.sleep(0.8)  # changed: away much longer than the (shortened) time to answer
    assert sessions.is_open(chat_id)
    assert services.kernels.executed == []
    with open_saved_tab(client, chat_id, workspace_id) as returned:
        card = events_until(returned, "ask.opened")[-1]
        answer(returned, ask_id, "skip")
        events_until(returned, "reply.ended")

    assert card["ask_id"] == ask_id


def test_should_restart_the_countdown_when_returning(
    client, model, services, sessions, monkeypatch
) -> None:
    monkeypatch.setattr(approval, "APPROVAL_TIMEOUT_SECONDS", 0.5)
    chat_id, workspace_id, _ask_id = ask_to_run_and_leave(client, model)
    time.sleep(0.4)  # away for less than the wait, then back

    with open_saved_tab(client, chat_id, workspace_id) as returned:
        events_until(returned, "ask.opened")
        started = time.monotonic()
        closed = events_until(returned, "ask.closed")[
            -1
        ]  # changed: no answer while looking
        waited = time.monotonic() - started
        events_until(returned, "reply.ended")

    assert closed["choice"] is None
    assert (
        waited >= 0.4
    )  # the wait started again on return instead of counting the time spent away
    assert services.kernels.executed == []


def test_should_skip_and_not_run_when_nobody_answers_in_view(
    client, model, services, sessions, monkeypatch
) -> None:
    monkeypatch.setattr(approval, "APPROVAL_TIMEOUT_SECONDS", 0.1)
    model.scripts += [
        [tool_call_chunk("notebook_run", {"code": "!ls"})],
        [text_chunk("Skipped safely")],
    ]
    with open_tab(client) as watcher:
        watcher.receive_json()
        time.sleep(0.05)
        with open_tab(client) as tab:  # changed: the chat stays in view
            chat_id = tab.receive_json()["chat_id"]
            tab.send_json({"type": "agent_mode.set", "mode": "manual"})
            tab.receive_json()
            send_message(tab, "Run cell")
            closed = events_until(tab, "ask.closed")[-1]
            events_until(tab, "reply.ended")
        seen = activities_until(watcher, chat_id, "idle")

    assert closed["choice"] is None
    assert services.kernels.executed == []
    changes = [
        a for i, a in enumerate(seen) if i == 0 or a != seen[i - 1]
    ]  # the same marker may be pushed again by a save
    assert changes[changes.index("waiting") :] == ["waiting", "replying", "idle"]


def test_should_refuse_a_second_answer_to_the_same_card(
    client, model, services, sessions
) -> None:
    model.scripts += [
        [tool_call_chunk("notebook_run", {"code": "!ls"})],
        [text_chunk("Done")],
    ]
    with open_tab(client) as tab:
        tab.receive_json()
        tab.send_json({"type": "agent_mode.set", "mode": "manual"})
        tab.receive_json()
        send_message(tab, "Run cell")
        ask_id = events_until(tab, "ask.opened")[-1]["ask_id"]
        answer(tab, ask_id, "run")
        answer(tab, ask_id, "run")  # changed: the same card answered twice
        error = events_until(tab, "error")[-1]
        events_until(tab, "reply.ended")

    assert error["code"] == "UNKNOWN_ASK"
    assert services.kernels.executed == ["!ls"]


# ---- Group 5 — Failure in the background (AC6) · API
# Baseline: A's model fails while the user is in B


def test_should_show_the_same_error_message_when_returning(
    client, model, services, sessions, monkeypatch
) -> None:
    release = gate_searches(monkeypatch)
    script_gated_search_then(model, RuntimeError("boom"))
    chat_id, workspace_id = start_reply_and_leave(client, "My question")
    release.set()
    settle()
    wait_until(lambda: not sessions.is_open(chat_id))

    with open_saved_tab(
        client, chat_id, workspace_id
    ) as returned:  # changed: back after the failure
        messages = ready_of(returned)["messages"]

    assert [m["text"] for m in messages] == ["My question", "Error: boom"]
    assert stored_messages(services.root, chat_id)[-1]["content"] == "Error: boom"


def test_should_not_leave_a_replying_marker_after_failure(
    client, model, services, sessions, monkeypatch
) -> None:
    release = gate_searches(monkeypatch)
    script_gated_search_then(model, RuntimeError("boom"))
    with open_tab(client) as watcher:
        watcher.receive_json()
        time.sleep(0.05)
        chat_id, _workspace = start_reply_and_leave(client)
        activities_until(watcher, chat_id, "replying")
        release.set()
        seen = activities_until(watcher, chat_id, "idle")

    assert seen[-1] == "idle"


# ---- Group 6 — App stops (AC7) · API (regression)
# Baseline: A has a finished step and "Part one" written while the user is in B


def test_should_save_finished_steps_when_app_stops_while_chat_is_in_background(
    client, model, services, sessions, monkeypatch
) -> None:
    release, chat_id, _workspace, _message_id = reply_in_progress(
        client, model, monkeypatch
    )

    with open_tab(client):  # the user is in B
        client.portal.call(
            sessions.flush_interrupted
        )  # changed: the app is shutting down
        saved = stored_messages(services.root, chat_id)
        release.set()
        wait_until(lambda: not sessions.is_open(chat_id))
        settle()

    assert (saved[-1]["content"], saved[-1]["interruption_reason"]) == (
        "Part one",
        "app_stopped",
    )
    assert any(e.get("display_output") == "found one" for e in saved)
    assert (
        stored_messages(services.root, chat_id) == saved
    )  # the stopped reply did not save over it
    listed = [c for g in sessions.chat_groups() for c in g.chats if c.id == chat_id]
    assert [c.activity for c in listed] == ["idle"]


# ---- Group S — Security · API
# Baseline: chat A replies in the default workspace; another workspace "beta" exists


def test_should_not_open_a_replying_chat_from_another_workspace(
    client, model, services, sessions, monkeypatch
) -> None:
    release = gate_searches(monkeypatch)
    script_gated_search_then(model, text_chunk("Done"))
    chat_id, _workspace = start_reply_and_leave(client)
    beta = project_service.create_project("Beta", services.root)

    with open_saved_tab(
        client, chat_id, beta.id
    ) as tab:  # changed: ask for A through another workspace
        first = tab.receive_json()
    release.set()
    wait_until(lambda: not sessions.is_open(chat_id))

    assert first == NOT_FOUND_TOAST  # no session.ready, so no running_reply
    assert (
        stored_messages(services.root, chat_id)[-1]["content"] == "Done"
    )  # A kept replying


def test_should_not_answer_chat_a_card_from_another_chat(
    client, model, services, sessions
) -> None:
    chat_id, workspace_id, ask_id = ask_to_run_and_leave(client, model)
    with (
        open_tab(client) as other,
        open_saved_tab(client, chat_id, workspace_id) as returned,
    ):
        other.receive_json()
        events_until(returned, "ask.opened")
        answer(other, ask_id, "run")  # changed: another chat answers A's card
        refused = receive_skipping_chat_list(other)
        executed_before = list(services.kernels.executed)
        answer(returned, ask_id, "skip")
        events_until(returned, "reply.ended")

    assert refused["code"] == "UNKNOWN_ASK"
    assert executed_before == [] and services.kernels.executed == []


def test_should_add_only_the_activity_value_to_the_list(
    client, model, services, sessions, monkeypatch
) -> None:
    release = gate_searches(monkeypatch, free_calls=1)
    script_part_one_then_search(model)
    with open_tab(client) as watcher:
        watcher.receive_json()
        time.sleep(0.05)
        with open_tab(client) as tab:
            chat_id = tab.receive_json()["chat_id"]
            send_message(tab, "Tell me")
            events_until(tab, "group.label")
        frame = events_until(watcher, "chats.changed")[-1]
        release.set()
        wait_until(lambda: not sessions.is_open(chat_id))

    chat = next(
        c for g in frame["chat_groups"] for c in g["chats"] if c["id"] == chat_id
    )
    assert set(chat) == {"id", "title", "is_naming", "activity"}
    assert "Part one" not in json.dumps(frame)


def test_should_not_send_tool_call_ids_or_raw_arguments_in_running_reply(
    client, model, services, sessions, monkeypatch
) -> None:
    release, chat_id, workspace_id, _message_id = reply_in_progress(
        client, model, monkeypatch
    )

    with open_saved_tab(client, chat_id, workspace_id) as returned:
        running = ready_of(returned)[
            "running_reply"
        ]  # changed: read what the page receives
        release.set()
        events_until(returned, "reply.ended")

    assert set(running) == {"message_id", "text", "group"}
    assert set(running["group"]) == {"label", "thinking", "steps"}
    assert all(set(step) == {"title", "output"} for step in running["group"]["steps"])
    assert "call-1" not in json.dumps(running) and "tool_call" not in json.dumps(
        running
    )
