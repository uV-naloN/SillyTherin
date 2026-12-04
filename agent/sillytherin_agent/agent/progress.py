"""One collapsible group per reply that holds all its work (thinking, searches,
page reads). Its title shows what is happening right now, then a summary."""

import time
from collections.abc import Callable

from sillytherin_agent.agent.ports import ProgressView, ThinkingStep, ToolStep

THINKING_LABEL = "Thinking"


class RecordedThinking:
    """A Thinking step that also hands its text to the Progress, so the turn can save it."""

    def __init__(self, step: ThinkingStep, progress: "Progress") -> None:
        self._step = step
        self._progress = progress

    async def stream(self, text: str) -> None:
        self._progress.thinking_text += text
        await self._step.stream(text)

    async def close(self) -> None:
        await self._step.close()


class RecordedToolStep:
    """A tool step that also hands its title and output to the Progress when it finishes, so a returning page can redraw it."""

    def __init__(self, step: ToolStep, progress: "Progress", title: str) -> None:
        self._step = step
        self._progress = progress
        self._title = title

    async def finish(self, output: str) -> None:
        self._progress.finished_steps.append((self._title, output))
        await self._step.finish(output)


class Progress:
    """Counts one reply's steps and time; `view` draws the group. Keeps the thinking text and summary for saving."""

    def __init__(
        self, view: ProgressView, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.view = view
        self.clock = clock
        self.steps = 0
        self.started = clock()
        self.label: str | None = None
        self.thinking_text = ""  # everything the model thought this reply
        self.summary: str | None = None  # the group's closing title once finished
        self.finished_steps: list[
            tuple[str, str]
        ] = []  # (title, output) of each tool step as the live view showed it

    @property
    def is_open(self) -> bool:
        return self.label is not None

    async def now(self, label: str) -> None:
        """Show `label` as the current activity, opening the group if needed."""
        if label != self.label:
            self.label = label
            await self.view.show_activity(label)

    async def step_started(self, label: str) -> None:
        self.steps += 1
        await self.now(label)

    async def start_thinking(self) -> ThinkingStep:
        await self.step_started(THINKING_LABEL)
        return RecordedThinking(await self.view.start_thinking(), self)

    async def start_tool_step(self, title: str) -> ToolStep:
        await self.step_started(title)
        return RecordedToolStep(await self.view.start_tool_step(title), self, title)

    async def finish(self) -> None:
        """Close the group with a summary title, e.g. "4 steps · 12s"."""
        if not self.is_open:
            return
        seconds = round(self.clock() - self.started)
        plural = "" if self.steps == 1 else "s"
        self.summary = f"{self.steps} step{plural} · {seconds}s"
        await self.view.close(self.summary)
        self.label = None
