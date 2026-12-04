"""One chat turn runs on the LangChain agent."""

import logging
from functools import partial
from types import SimpleNamespace

from sillytherin_agent.features.chat.service.session_init import HISTORY_KEY
from sillytherin_agent.features.chat.service.turn import TurnHooks
from tests.fakes.agent import history_of, ready_chat
from tests.fakes.scripted_chat_model import reasoning_chunk, text_chunk, tool_call_chunk

# ---- One turn on the LangChain engine · unit with a fake chat model
# Baseline: Given a fake streaming chat model that answers "Hello", a FakeProgressView and a fake answer view · When run_turn runs one message


def test_answer_streams_into_the_reply(run_one_turn, scripted):
    # Changed: nothing
    # Then: the view got deltas joining to "Hello"; history gained the message and the answer
    # Demonstrates: the engine streams like today
    scripted.scripts.append([text_chunk("Hel"), text_chunk("lo")])
    run = run_one_turn()
    assert ("".join(run.answer.streamed), run.answer.final) == ("Hello", "Hello")
    assert history_of(run)[1:] == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "Hello"},
    ]


def test_tool_call_runs_and_its_result_reaches_the_model(
    run_one_turn, scripted, searches
):
    # Changed: the model calls web_search, then answers
    # Then: one tool step; the second model call sees the tool result
    # Demonstrates: the tool loop works
    scripted.scripts += [
        [tool_call_chunk("web_search", {"query": "cats"})],
        [text_chunk("Done")],
    ]
    run = run_one_turn()
    assert searches == [{"query": "cats"}]
    assert [step.output for step in run.progress.tool_steps] == ["2 results"]
    assert scripted.requests[1]["messages"][-1] == {
        "role": "tool",
        "tool_call_id": "call-1",
        "content": "Result: https://found.example/page",
    }
    assert run.answer.final == "Done"


def test_reasoning_opens_a_thinking_step_before_the_answer(run_one_turn, scripted):
    # Changed: the model streams reasoning first
    # Then: a Thinking step opened, then closed before the first answer text
    # Demonstrates: thinking shows before the answer
    scripted.scripts.append(
        [reasoning_chunk("Let me "), reasoning_chunk("think"), text_chunk("Answer")]
    )
    run = run_one_turn()
    assert run.progress.thinking == ["Let me ", "think"]
    assert "Writing answer" in run.progress.labels
    assert run.answer.final == "Answer"


def test_empty_answer_shows_the_empty_response_note(run_one_turn, scripted):
    # Changed: the model returns nothing
    # Then: the reply is "(The model returned an empty response.)"
    # Demonstrates: an empty answer is explained
    scripted.scripts.append([text_chunk("")])
    assert run_one_turn().answer.final == "(The model returned an empty response.)"


def test_unknown_tool_name_fails_the_step_not_the_turn(run_one_turn, scripted):
    # Changed: the model calls a tool named nope
    # Then: the step shows a safe unavailable-tool message and the turn still finishes
    # Demonstrates: bad calls don't crash the chat
    scripted.scripts += [[tool_call_chunk("nope", {})], [text_chunk("Sorry")]]
    run = run_one_turn()
    step = run.progress.tool_steps[0]
    assert step.title == "Unavailable tool" and step.output.startswith("Failed:")
    assert run.answer.final == "Sorry"


def test_bad_tool_arguments_never_run_the_tool(run_one_turn, scripted, searches):
    scripted.scripts += [
        [tool_call_chunk("web_search", {"query": False})],
        [text_chunk("Done")],
    ]
    run = run_one_turn()
    assert searches == []
    assert run.answer.final == "Done"


# ---- A turn sends the saved chat as it is and reports how many messages it sends · unit with a fake chat model
# Baseline: Given ready_chat() holding the system prompt and five earlier turns (user and assistant of 150 characters each), the message "hi", and a model that answers "ok" (12 entries)


class FailingScript:
    """A model script that fails as soon as the model starts to answer."""

    def __iter__(self):
        raise RuntimeError("down")


def long_chat():
    """A chat with five earlier question-and-answer turns after the system prompt."""
    chat = ready_chat()
    for n in range(5):
        chat.get(HISTORY_KEY).extend(
            [
                {"role": "user", "content": f"q{n}".ljust(150, "x")},
                {"role": "assistant", "content": f"a{n}".ljust(150, "x")},
            ]
        )
    return chat


def test_a_long_chat_is_sent_to_the_model_as_it_is(run_one_turn, scripted):
    # Changed: nothing
    # Then: the model gets all 12 entries in order, the first earlier question included
    chat = long_chat()
    earlier = list(chat.get(HISTORY_KEY))
    scripted.scripts.append([text_chunk("ok")])
    run = run_one_turn(chat)
    assert scripted.requests[0]["messages"] == [
        *earlier,
        {"role": "user", "content": "hi"},
    ]
    assert len(scripted.requests[0]["messages"]) == 12
    assert run.answer.final == "ok"


def test_every_message_logs_how_many_messages_it_sends(run_one_turn, scripted, caplog):
    # Changed: the log is captured
    # Then: one record reads "chat_context messages=12" and holds no message text
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    scripted.scripts.append([text_chunk("ok")])
    run_one_turn(long_chat())
    assert [
        r.getMessage()
        for r in caplog.records
        if r.getMessage().startswith("chat_context")
    ] == ["chat_context messages=12"]


def test_the_turn_tells_its_hook_the_count_once(run_one_turn, turn_runner, scripted):
    # Changed: the turn runs with a hook that records the count and how many model calls had happened
    # Then: the hook was told 12 once, before the model was called
    seen: list[tuple[int, int]] = []
    hooks = TurnHooks(
        on_chat_length=lambda messages: seen.append((messages, len(scripted.requests)))
    )
    scripted.scripts.append([text_chunk("ok")])
    run_one_turn(long_chat(), run_reply=partial(turn_runner, hooks=hooks))
    assert seen == [(12, 0)]


def test_a_background_download_note_counts_as_a_sent_message(
    run_one_turn, turn_runner, turn_services, scripted, caplog
):
    # Changed: a background download finished, so take_notes returns a note
    # Then: the log line and the hook both report 13
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    turn_services.datasets = SimpleNamespace(
        take_notes=lambda _session_id: "A download finished."
    )
    seen: list[int] = []
    scripted.scripts.append([text_chunk("ok")])
    run_one_turn(
        long_chat(),
        run_reply=partial(turn_runner, hooks=TurnHooks(on_chat_length=seen.append)),
    )
    assert seen == [13]
    assert [
        r.getMessage()
        for r in caplog.records
        if r.getMessage().startswith("chat_context")
    ] == ["chat_context messages=13"]
    assert scripted.requests[0]["messages"][-1] == {
        "role": "system",
        "content": "A download finished.",
    }


def test_a_failed_reply_in_a_long_chat_keeps_the_whole_history(run_one_turn, scripted):
    # Changed: the model fails
    # Then: the answer is the error; the history holds every earlier entry, the message and the error, nothing dropped
    chat = long_chat()
    earlier = list(chat.get(HISTORY_KEY))
    scripted.scripts.append(FailingScript())
    run = run_one_turn(chat)
    assert run.answer.final == "Error: down"
    assert history_of(run) == [
        *earlier,
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "Error: down"},
    ]
