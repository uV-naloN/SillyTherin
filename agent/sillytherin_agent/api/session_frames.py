"""Messages about the chat itself: opening it, prompts, toasts, settings, the notebook panel and errors."""

from typing import Annotated, Any, Literal

from pydantic import Field

from sillytherin_agent.features.chat.schemas import (
    DEFAULT_AGENT_MODE,
    AgentMode,
    ChatLine,
    WorkGroupLine,
)
from sillytherin_agent.features.chat_history.constants import HISTORY_PAGE_SIZE
from sillytherin_agent.features.chat_history.schemas import ChatGroupView
from sillytherin_agent.shared.ui import Choice, Picker, SettingSwitch, ToastKind
from sillytherin_agent.shared.wire import MAX_ID_CHARS, EventError, ServerEvent


class RunningReply(ServerEvent):
    """The reply that is still being written in the chat just opened: what the page missed while it was elsewhere."""

    message_id: str = Field(
        min_length=1, max_length=MAX_ID_CHARS
    )  # the id the next reply.delta / step.done / reply.ended carry
    text: str  # the answer so far; empty if the model has not written yet
    group: WorkGroupLine | None = None  # the work shown above the answer so far


class SessionReady(ServerEvent):
    """The chat is open: everything the page draws first."""

    type: Literal["session.ready"] = "session.ready"
    chat_id: str
    messages: list[ChatLine]  # empty for a new chat; the chat so far after a reconnect
    pickers: list[Picker]
    settings: list[SettingSwitch]
    panel: dict[str, Any]  # NotebookProps of the chat's project
    agent_mode: AgentMode = DEFAULT_AGENT_MODE
    chat_groups: list[ChatGroupView] = Field(default_factory=list)
    has_more_before: bool = (
        False  # older messages than `messages` exist; ask with chat.history.before
    )
    running_reply: RunningReply | None = (
        None  # CH-4: set only when the chat is replying right now
    )


class ChatHistoryPage(ServerEvent):
    """An older page of the open chat's messages, oldest first."""

    type: Literal["chat.history.page"] = "chat.history.page"
    messages: list[ChatLine] = Field(max_length=HISTORY_PAGE_SIZE)
    has_more_before: bool


class AgentModeChanged(ServerEvent):
    type: Literal["agent_mode.changed"] = "agent_mode.changed"
    mode: AgentMode


class ChatClosed(ServerEvent):
    """The chat the page asked to resume no longer exists (the app restarted); a new one follows."""

    type: Literal["chat.closed"] = "chat.closed"


class ChatDeleted(ServerEvent):
    """A saved chat was deleted; sent to the tab that shows it."""

    type: Literal["chat.deleted"] = "chat.deleted"
    chat_id: str
    by_you: bool  # true when the tab that receives this sent the delete itself


class ChatMessage(ServerEvent):
    """A message from outside the reply, such as a finished download."""

    type: Literal["chat.message"] = "chat.message"
    text: str


class AskOpened(ServerEvent):
    type: Literal["ask.opened"] = "ask.opened"
    ask_id: str
    markdown: str
    choices: list[Choice]


class KaggleDownloadAskOpened(AskOpened):
    """A standalone chat prompt correlated with its still-pending picker action."""

    purpose: Literal["kaggle_download"] = "kaggle_download"
    request_id: Annotated[str, Field(min_length=1, max_length=MAX_ID_CHARS)]


class AskClosed(ServerEvent):
    """The prompt was answered or timed out; `choice` is None on timeout."""

    type: Literal["ask.closed"] = "ask.closed"
    ask_id: str
    choice: str | None


class Toast(ServerEvent):
    type: Literal["toast"] = "toast"
    kind: ToastKind
    text: str


class SettingsChanged(ServerEvent):
    type: Literal["settings.changed"] = "settings.changed"
    switches: list[SettingSwitch]


class PickersChanged(ServerEvent):
    type: Literal["pickers.changed"] = "pickers.changed"
    pickers: list[Picker]


class PanelPropsEvent(ServerEvent):
    """New panel props pushed from another tab or a download."""

    type: Literal["panel.props"] = "panel.props"
    props: dict[str, Any]


class PanelResult(ServerEvent):
    """The reply to one `panel.action`: props, or props with `error`."""

    type: Literal["panel.result"] = "panel.result"
    request_id: str
    result: dict[str, Any] | list[Any]


class ErrorEvent(ServerEvent):
    """A refused event; never a stack trace."""

    type: Literal["error"] = "error"
    code: EventError
    message: str


class NotebookRequest(ServerEvent):
    """Ask the page to read, run or correct a cell in the notebook open in JupyterLab; the page answers with `notebook.result`."""

    type: Literal["notebook.request"] = "notebook.request"
    request_id: str
    op: Literal["read", "run", "edit"]
    args: dict[str, Any]
