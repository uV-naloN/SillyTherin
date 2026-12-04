"""The chat ports for one browser tab: each one turns calls into events on that chat's socket."""

import asyncio
import logging
import re
import secrets
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractContextManager, nullcontext
from typing import Literal, Protocol

from sillytherin_agent.agent.models import ReplyInterruptionReason
from sillytherin_agent.agent.ports import ThinkingStep, ToolStep
from sillytherin_agent.agent.tool_kit import (
    APPROVAL_TIMEOUT_SECONDS,
    DOWNLOAD_CHOICE,
    DOWNLOAD_OR_SKIP,
)
from sillytherin_agent.api.frames import (
    AskClosed,
    AskOpened,
    ChatMessage,
    GroupDone,
    GroupLabel,
    KaggleDownloadAskOpened,
    KagglePopup,
    ModelSwitched,
    PanelPropsEvent,
    PickersChanged,
    ReplyDelta,
    ReplyEnded,
    ReplyStarted,
    ServerEvent,
    SettingsChanged,
    StepDone,
    ThinkingDelta,
    Toast,
)
from sillytherin_agent.features.chat_history.schemas import ChatGroupView, ChatsChanged
from sillytherin_agent.features.datasets.service.downloads import human_size
from sillytherin_agent.features.kaggle.models import KaggleApprovalOffer
from sillytherin_agent.features.kaggle.service import (
    WAITING_POPUP_MESSAGE,
    SignInPopupState,
)
from sillytherin_agent.features.notebook.schemas import NotebookProps
from sillytherin_agent.shared.ui import Choice, Picker, SettingSwitch, ToastKind

PROMPT_ID_BYTES = (
    16  # prompt ids are unguessable, so one chat can't answer another's prompt
)
WAIT_SLICE_SECONDS = (
    0.25  # how often a waiting prompt checks whether a page is looking at its chat
)
AnswerOutcome = Literal["accepted", "unknown", "unoffered"]
AnswerWaitScope = Callable[[], AbstractContextManager[None]]


log = logging.getLogger(__name__)


class EventSender(Protocol):
    """Sends one event to the chat's page; a closed page drops it silently."""

    async def send(self, event: ServerEvent) -> None: ...


class AnswerEventSender(EventSender, Protocol):
    async def try_send(self, event: ServerEvent) -> bool: ...


class InMemoryChatState:
    """One chat's values, kept in memory only: they go when the chat closes."""

    def __init__(self, session_id: str) -> None:
        self._session_id = session_id
        self._values: dict[str, object] = {}

    @property
    def session_id(self) -> str:
        return self._session_id

    def get(self, key: str) -> object | None:
        return self._values.get(key)

    def set(self, key: str, value: object) -> None:
        self._values[key] = value


class SocketAnswerView:
    def __init__(self, sender: AnswerEventSender, message_id: str) -> None:
        self._sender = sender
        self._message_id = message_id
        self._has_started = False
        self._start_accepted = False

    async def stream(self, text: str) -> bool:
        await self._start_once()
        accepted = await self._sender.try_send(
            ReplyDelta(message_id=self._message_id, text=text)
        )
        return self._start_accepted and accepted

    async def finish(
        self, text: str, *, interruption_reason: ReplyInterruptionReason | None = None
    ) -> bool:
        await self._start_once()
        return await self._sender.try_send(
            ReplyEnded(
                message_id=self._message_id,
                text=text,
                interruption_reason=interruption_reason,
            ),
        )

    async def _start_once(self) -> None:
        if not self._has_started:
            self._has_started = True
            self._start_accepted = await self._sender.try_send(
                ReplyStarted(message_id=self._message_id)
            )


class SocketThinkingStep:
    def __init__(self, sender: EventSender, message_id: str) -> None:
        self._sender = sender
        self._message_id = message_id

    async def stream(self, text: str) -> None:
        await self._sender.send(ThinkingDelta(message_id=self._message_id, text=text))

    async def close(self) -> None:
        """The page closes the Thinking step when the answer starts, so there is nothing to send."""


class SocketToolStep:
    def __init__(self, sender: EventSender, message_id: str, title: str) -> None:
        self._sender = sender
        self._message_id = message_id
        self._title = title

    async def finish(self, output: str) -> None:
        await self._sender.send(
            StepDone(message_id=self._message_id, title=self._title, output=output)
        )


class SocketProgressView:
    def __init__(self, sender: EventSender, message_id: str) -> None:
        self._sender = sender
        self._message_id = message_id

    async def show_activity(self, label: str) -> None:
        await self._sender.send(GroupLabel(message_id=self._message_id, label=label))

    async def start_thinking(self) -> ThinkingStep:
        return SocketThinkingStep(self._sender, self._message_id)

    async def start_tool_step(self, title: str) -> ToolStep:
        return SocketToolStep(self._sender, self._message_id, title)

    async def close(self, summary: str) -> None:
        await self._sender.send(GroupDone(message_id=self._message_id, label=summary))


class OpenPrompts:
    """The prompts one chat has open, by unguessable id; each id can be answered once."""

    def __init__(self) -> None:
        self._waiting: dict[str, tuple[frozenset[str], asyncio.Future[str]]] = {}
        self._cards: dict[
            str, AskOpened
        ] = {}  # the card of each open prompt, to show again to a page that returns

    def open(self, choices: Sequence[Choice]) -> tuple[str, asyncio.Future[str]]:
        ask_id = secrets.token_urlsafe(PROMPT_ID_BYTES)
        answer = asyncio.get_running_loop().create_future()
        self._waiting[ask_id] = (frozenset(choice.id for choice in choices), answer)
        return ask_id, answer

    def answer(self, ask_id: str, choice: str) -> AnswerOutcome:
        """Resolve the prompt; an unknown, closed or already answered id, or an unoffered choice, changes nothing."""
        waiting = self._waiting.get(ask_id)
        if waiting is None:
            return "unknown"
        offered, answer = waiting
        if answer.done():
            self.expire(ask_id)
            return "unknown"
        if choice not in offered:
            return "unoffered"
        del self._waiting[ask_id]
        self._cards.pop(ask_id, None)
        answer.set_result(choice)
        return "accepted"

    def expire(self, ask_id: str) -> None:
        """Forget the prompt after a timeout, so a late answer is refused."""
        self._waiting.pop(ask_id, None)
        self._cards.pop(ask_id, None)

    def remember(self, card: AskOpened) -> None:
        """Keep a card for as long as its prompt is open."""
        self._cards[card.ask_id] = card

    def open_cards(self) -> list[AskOpened]:
        """The cards still waiting for an answer, to show again to a page that returns to the chat."""
        return [card for ask_id, card in self._cards.items() if ask_id in self._waiting]


class WebSocketPromptAdapter:
    def __init__(
        self,
        sender: EventSender,
        prompts: OpenPrompts,
        *,
        answer_wait: AnswerWaitScope = nullcontext,
        is_viewed: Callable[[], bool] | None = None,
        on_waiting_changed: Callable[[bool], Awaitable[None]] | None = None,
    ) -> None:
        self._sender = sender
        self._prompts = prompts
        self._answer_wait = answer_wait
        # CH-4: `is_viewed` says a page is attached to the chat (the 2-minute countdown runs only then, Q2);
        # `on_waiting_changed(True/False)` marks the chat "waiting" / "replying" in the list
        self._is_viewed = is_viewed
        self._on_waiting_changed = on_waiting_changed

    async def ask_kaggle_download(
        self, request_id: str, offer: KaggleApprovalOffer
    ) -> bool:
        choices = list(DOWNLOAD_OR_SKIP)
        ask_id, answer = self._prompts.open(choices)
        name = plain_prompt_label(offer.dataset_name)
        project = plain_prompt_label(offer.selection.project_id)
        markdown = f"Download {name} into {project}? **{human_size(offer.download_bytes)}** will be downloaded."
        opened = KaggleDownloadAskOpened(
            ask_id=ask_id, request_id=request_id, markdown=markdown, choices=choices
        )
        choice = await self._await_choice(opened, answer, APPROVAL_TIMEOUT_SECONDS)
        return choice == DOWNLOAD_CHOICE.id

    async def ask_choice(
        self, markdown: str, choices: Sequence[Choice], timeout_seconds: int
    ) -> str | None:
        ask_id, answer = self._prompts.open(choices)
        opened = AskOpened(ask_id=ask_id, markdown=markdown, choices=list(choices))
        self._prompts.remember(
            opened
        )  # not the Kaggle download card: it belongs to a pending action of one socket
        return await self._await_choice(opened, answer, timeout_seconds)

    async def _wait_for_answer(
        self, answer: asyncio.Future[str], timeout_seconds: float
    ) -> str:
        """The answer; TimeoutError after `timeout_seconds` of a page looking at the chat. Away, the card waits as long as it takes."""
        if self._is_viewed is None:
            return await asyncio.wait_for(answer, timeout_seconds)
        loop = asyncio.get_running_loop()
        deadline: float | None = (
            None  # set while a page is looking; the countdown starts again after every absence
        )
        while True:
            if self._is_viewed():
                deadline = (
                    deadline if deadline is not None else loop.time() + timeout_seconds
                )
            else:
                deadline = None
            wait = (
                WAIT_SLICE_SECONDS
                if deadline is None
                else max(0.0, min(WAIT_SLICE_SECONDS, deadline - loop.time()))
            )
            await asyncio.wait({answer}, timeout=wait)
            if answer.done():
                return answer.result()
            if deadline is not None and loop.time() >= deadline and self._is_viewed():
                raise TimeoutError

    async def _await_choice(
        self, opened: AskOpened, answer: asyncio.Future[str], timeout_seconds: int
    ) -> str | None:
        log.debug(
            "question %s opened (page attached=%s) -> chat marked waiting",
            opened.ask_id[:8],
            self._is_viewed() if self._is_viewed else None,
        )
        if self._on_waiting_changed is not None:
            await self._on_waiting_changed(True)
        choice: str | None = (
            None  # still None if the wait is cancelled, so the closing log has a value
        )
        try:
            await self._sender.send(opened)
            with self._answer_wait():
                choice = await self._wait_for_answer(answer, timeout_seconds)
        except TimeoutError:
            choice = None  # nobody answered: the tool treats it as Skip
        finally:
            log.debug("question %s closed (answer=%s)", opened.ask_id[:8], choice)
            self._prompts.expire(opened.ask_id)
            if self._on_waiting_changed is not None:
                await self._on_waiting_changed(False)
        await self._sender.send(AskClosed(ask_id=opened.ask_id, choice=choice))
        return choice


def plain_prompt_label(text: str) -> str:
    # Code spans prevent GitHub-flavored Markdown from autolinking an upstream title.
    label = " ".join(text.split())
    fence = "`" * (1 + max(map(len, re.findall(r"`+", label)), default=0))
    return f"{fence} {label} {fence}"


class SocketToaster:
    def __init__(self, sender: EventSender) -> None:
        self._sender = sender

    async def show_toast(self, text: str, kind: ToastKind) -> None:
        await self._sender.send(Toast(kind=kind, text=text))


class SocketChatPoster:
    def __init__(self, sender: EventSender) -> None:
        self._sender = sender

    async def post(self, text: str) -> None:
        await self._sender.send(ChatMessage(text=text))


class SocketChatListSink:
    def __init__(self, sender: EventSender) -> None:
        self._sender = sender

    async def send_chat_groups(self, groups: list[ChatGroupView]) -> None:
        await self._sender.send(ChatsChanged(chat_groups=groups))


class SocketPanelSink:
    def __init__(self, sender: EventSender) -> None:
        self._sender = sender

    async def show_panel(self, props: NotebookProps) -> None:
        await self._sender.send(PanelPropsEvent(props=dict(props)))


class SocketSettingsView:
    def __init__(self, sender: EventSender) -> None:
        self._sender = sender

    async def show_settings(self, switches: Sequence[SettingSwitch]) -> dict[str, bool]:
        await self._sender.send(SettingsChanged(switches=list(switches)))
        return {switch.id: switch.initial for switch in switches}

    async def show_pickers(self, pickers: Sequence[Picker]) -> None:
        await self._sender.send(PickersChanged(pickers=list(pickers)))

    async def show_model_switched(self, text: str) -> None:
        await self._sender.send(ModelSwitched(text=text))


class SocketSignInPopup:
    """The Kaggle sign-in pop-up in the chat that turned the switch on."""

    def __init__(self, sender: EventSender) -> None:
        self._sender = sender
        self._authorize_url = ""

    async def show(self, authorize_url: str) -> None:
        self._authorize_url = authorize_url
        await self._sender.send(
            KagglePopup(
                state="waiting",
                authorize_url=authorize_url,
                message=WAITING_POPUP_MESSAGE,
            )
        )

    async def finish(self, state: SignInPopupState, message: str) -> None:
        await self._sender.send(
            KagglePopup(state=state, authorize_url=self._authorize_url, message=message)
        )
