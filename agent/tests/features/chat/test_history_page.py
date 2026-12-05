"""CH-2: the visible messages of a saved chat, with each reply's work group, in pages of 50."""

from sillytherin_agent.features.chat.rules import history_page
from sillytherin_agent.features.chat_history.constants import HISTORY_PAGE_SIZE


def tool_round(call_id: str, name: str, content: str, **extra) -> list[dict]:
    return [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": name, "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": call_id, "content": content, **extra},
    ]


def conversation(turns: int) -> list[dict]:
    history = [{"role": "system", "content": "prompt"}]
    for n in range(turns):
        history += [
            {"role": "user", "content": f"q{n}"},
            {"role": "assistant", "content": f"a{n}"},
        ]
    return history


def test_a_reply_gets_its_work_group_built_from_the_stored_rows() -> None:
    # Baseline: one question, one tool round, one answer
    history = [
        {"role": "system", "content": "prompt"},
        {"role": "user", "content": "Weather?"},
        *tool_round(
            "t1",
            "web_search",
            "for the model",
            title="Web search: hanoi",
            display_output="3 results",
        ),
        {
            "role": "assistant",
            "content": "Sunny.",
            "thinking": "Let me search.",
            "work_label": "2 steps · 4s",
        },
    ]

    lines, has_more = history_page(history)  # changed: read the page

    assert [(line.index, line.role, line.text) for line in lines] == [
        (0, "user", "Weather?"),
        (1, "assistant", "Sunny."),
    ]
    assert lines[0].group is None
    group = lines[1].group
    assert (group.label, group.thinking) == ("2 steps · 4s", "Let me search.")
    assert [(s.title, s.output) for s in group.steps] == [
        ("Web search: hanoi", "3 results")
    ]
    assert has_more is False


def test_rows_saved_before_display_output_fall_back_to_the_model_text() -> None:
    history = [
        {"role": "user", "content": "q"},
        *tool_round("t1", "web_search", "for the model"),
        {"role": "assistant", "content": "a"},
    ]

    group = history_page(history)[0][1].group

    assert [(s.title, s.output) for s in group.steps] == [
        ("web_search", "for the model")
    ]
    assert group.label is None


def test_a_reply_without_work_has_no_group_and_keeps_its_interruption_reason() -> None:
    history = [
        {"role": "user", "content": "q"},
        {"role": "assistant", "content": "Hel", "interruption_reason": "app_stopped"},
    ]

    line = history_page(history)[0][1]

    assert line.group is None
    assert line.interruption_reason == "app_stopped"


def test_the_newest_page_has_the_last_50_messages() -> None:
    lines, has_more = history_page(conversation(60))  # 120 visible messages

    assert (lines[0].index, lines[-1].index) == (70, 119)
    assert len(lines) == HISTORY_PAGE_SIZE and has_more is True


def test_an_older_page_ends_before_the_given_index() -> None:
    history = conversation(60)

    middle, middle_more = history_page(history, before_index=70)
    first, first_more = history_page(history, before_index=20)

    assert ([line.index for line in middle], middle_more) == (list(range(20, 70)), True)
    assert ([line.index for line in first], first_more) == (list(range(20)), False)


def test_a_short_chat_is_one_page_with_nothing_older() -> None:
    lines, has_more = history_page(conversation(3))

    assert [line.index for line in lines] == [0, 1, 2, 3, 4, 5] and has_more is False
