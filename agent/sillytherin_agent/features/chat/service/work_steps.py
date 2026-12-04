"""What a reopened chat needs to redraw a reply's work, as the live view showed it.

The turn notes each step's title and output (the output is the tool's UI text, which the model never sees)
plus the reply's thinking and closing label. The chat's history stays plain; the saver attaches these keys
to the rows it stores.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

from sillytherin_agent.agent.history import from_langchain, parse_arguments
from sillytherin_agent.agent.progress import Progress
from sillytherin_agent.agent.tool_progress import step_output
from sillytherin_agent.features.chat.schemas import ToolStepLine, WorkGroupLine
from sillytherin_agent.features.chat_history.constants import (
    DISPLAY_OUTPUT_KEY,
    SHUTDOWN_REASON,
    STEP_TITLE_KEY,
    THINKING_KEY,
    WORK_LABEL_KEY,
)


@dataclass(frozen=True)
class StepDisplay:
    title: str
    output: str


@dataclass(frozen=True)
class TurnWork:
    """One finished reply's work group: its steps by tool-call id, its thinking and its closing label."""

    steps: dict[str, StepDisplay] = field(default_factory=dict)
    thinking: str = ""
    label: str | None = None


def record_work(
    rows: list[dict],
    added: list[BaseMessage],
    step_title_for: Callable[[str, dict], str],
    progress: Progress,
) -> TurnWork:
    calls = {
        call["id"]: call["function"]
        for row in rows
        for call in row.get("tool_calls", [])
    }
    outputs = {
        m.tool_call_id: step_output(m) for m in added if isinstance(m, ToolMessage)
    }
    steps = {}
    for call_id, output in outputs.items():
        call = calls.get(call_id, {"name": "", "arguments": "{}"})
        steps[call_id] = StepDisplay(
            step_title_for(call["name"], parse_arguments(call["arguments"])), output
        )
    return TurnWork(
        steps=steps, thinking=progress.thinking_text, label=progress.summary
    )


def attach_work(
    entries: list[dict[str, Any]], work: TurnWork | None
) -> list[dict[str, Any]]:
    """The entries about to be stored, with this turn's work keys added to its tool rows and final answer."""
    if work is None:
        return entries
    attached = []
    for entry in entries:
        step = (
            work.steps.get(entry.get("tool_call_id", ""))
            if entry.get("role") == "tool"
            else None
        )
        if step is not None:
            entry = {
                **entry,
                STEP_TITLE_KEY: step.title,
                DISPLAY_OUTPUT_KEY: step.output,
            }
        attached.append(entry)
    if (
        attached
        and attached[-1].get("role") == "assistant"
        and (work.label is not None or work.thinking)
    ):
        extra = {
            **({WORK_LABEL_KEY: work.label} if work.label is not None else {}),
            **({THINKING_KEY: work.thinking} if work.thinking else {}),
        }
        attached[-1] = {**attached[-1], **extra}
    return attached


def running_work(turn: "InFlightTurn") -> WorkGroupLine | None:
    """The work group of the running reply so far: what is happening now, the thinking and the finished steps."""
    progress = turn.progress
    steps = [
        ToolStepLine(title=title, output=output)
        for title, output in progress.finished_steps
    ]
    if progress.label is None and not progress.thinking_text and not steps:
        return None
    return WorkGroupLine(
        label=progress.label, thinking=progress.thinking_text, steps=steps
    )


INTERRUPTED_EMPTY = "(The app stopped before this reply finished.)"


@dataclass
class InFlightTurn:
    """A reply that is running: what a shutdown needs to save its finished steps."""

    progress: Progress
    answer_text: Callable[[], str]
    step_title_for: Callable[[str, dict], str]
    added: list[BaseMessage] = field(default_factory=list)

    def observe(self, added: list[BaseMessage]) -> None:
        self.added = list(added)


def completed_rounds(added: list[BaseMessage]) -> list[BaseMessage]:
    """The tool calls whose results all arrived, with those results; a half-finished round is left out."""
    result_ids = {m.tool_call_id for m in added if isinstance(m, ToolMessage)}
    kept: list[BaseMessage] = []
    kept_call_ids: set[str] = set()
    for message in added:
        if (
            isinstance(message, AIMessage)
            and message.tool_calls
            and all(c["id"] in result_ids for c in message.tool_calls)
        ):
            kept.append(message)
            kept_call_ids.update(c["id"] for c in message.tool_calls)
    kept.extend(
        m
        for m in added
        if isinstance(m, ToolMessage) and m.tool_call_id in kept_call_ids
    )
    order = {id(m): n for n, m in enumerate(added)}
    return sorted(kept, key=lambda m: order[id(m)])


def interrupted_turn(
    stored: list[dict[str, Any]], turn: InFlightTurn
) -> tuple[int, list[dict[str, Any]]]:
    """Where the running reply starts in the stored chat, and its entries: the question, the finished steps, the text so far."""
    start = (
        len(stored) - 1
    )  # the question is the last stored entry until the reply's rounds are added
    rounds = completed_rounds(turn.added)
    rows = from_langchain(rounds)
    work = record_work(rows, rounds, turn.step_title_for, turn.progress)
    final = {
        "role": "assistant",
        "content": turn.answer_text() or INTERRUPTED_EMPTY,
        "interruption_reason": SHUTDOWN_REASON,
    }
    return start, attach_work([stored[start], *rows, final], work)
