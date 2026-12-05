"""The messages the page and the server send each other over a chat's WebSocket.

Every message is JSON with a `type`. Page events are checked strictly: a wrong type is
refused rather than converted, and fields the page may not set are dropped.
"""

from typing import Annotated, Any, Literal

from pydantic import Field, TypeAdapter, ValidationError

from sillytherin_agent.api.session_frames import (
    AgentModeChanged,
    AskClosed,
    AskOpened,
    ChatClosed,
    ChatDeleted,
    ChatHistoryPage,
    ChatMessage,
    ErrorEvent,
    KaggleDownloadAskOpened,
    NotebookRequest,
    PanelPropsEvent,
    PanelResult,
    PickersChanged,
    SessionReady,
    SettingsChanged,
    Toast,
)
from sillytherin_agent.features.chat.schemas import (
    AgentModeSet,
    AskAnswer,
    ChatDelete,
    ChatHistoryBefore,
    ChatLine,
    ChatSend,
    ChatStop,
    GroupDone,
    GroupLabel,
    ModelSwitched,
    ReplyContentFields,
    ReplyDelta,
    ReplyEnded,
    ReplyStarted,
    SettingsUpdate,
    StepDone,
    ThinkingDelta,
    ToolStepLine,
    WorkGroupLine,
)
from sillytherin_agent.features.kaggle.schemas import KagglePopup
from sillytherin_agent.shared.wire import (
    MAX_FRAME_BYTES,
    MAX_ID_CHARS,
    MAX_MESSAGE_CHARS,
    EventError,
    PageEvent,
    ServerEvent,
)

__all__ = [
    "MAX_FRAME_BYTES",
    "MAX_ID_CHARS",
    "MAX_MESSAGE_CHARS",
    "AgentModeChanged",
    "AgentModeSet",
    "AnyPageEvent",
    "AskAnswer",
    "AskClosed",
    "AskOpened",
    "ChatClosed",
    "ChatDelete",
    "ChatDeleted",
    "ChatHistoryBefore",
    "ChatHistoryPage",
    "ChatLine",
    "ChatMessage",
    "ChatSend",
    "ChatStop",
    "ErrorEvent",
    "EventError",
    "GroupDone",
    "GroupLabel",
    "KaggleDownloadAskOpened",
    "KagglePopup",
    "ModelSwitched",
    "NotebookRequest",
    "NotebookResult",
    "PageEvent",
    "PanelAction",
    "PanelPropsEvent",
    "PanelResult",
    "PickersChanged",
    "ReplyContentFields",
    "ReplyDelta",
    "ReplyEnded",
    "ReplyStarted",
    "ServerEvent",
    "SessionReady",
    "SettingsChanged",
    "SettingsUpdate",
    "StepDone",
    "ThinkingDelta",
    "Toast",
    "ToolStepLine",
    "WorkGroupLine",
    "parse_page_event",
]


class PanelAction(PageEvent):
    """A Notebook panel action; `name` and `payload` are checked against the panel's own allow-list."""

    type: Literal["panel.action"]
    request_id: str = Field(min_length=1, max_length=MAX_ID_CHARS)
    name: str = Field(min_length=1, max_length=MAX_ID_CHARS)
    payload: dict[str, Any]


class NotebookResult(PageEvent):
    """The page's answer to one `notebook.request`: the result, or an error message for the model."""

    type: Literal["notebook.result"]
    request_id: str = Field(min_length=1, max_length=MAX_ID_CHARS)
    ok: bool
    result: dict[str, Any] = Field(default_factory=dict)
    error: str = Field(default="", max_length=2000)


AnyPageEvent = Annotated[
    ChatSend
    | AgentModeSet
    | ChatStop
    | SettingsUpdate
    | AskAnswer
    | ChatHistoryBefore
    | ChatDelete
    | PanelAction
    | NotebookResult,
    Field(discriminator="type"),
]


_PAGE_EVENTS: TypeAdapter[PageEvent] = TypeAdapter(AnyPageEvent)


def parse_page_event(frame: str) -> PageEvent:
    """The event in one socket frame; raises ValueError for anything that isn't a valid page event."""
    try:
        return _PAGE_EVENTS.validate_json(frame)
    except ValidationError as e:
        raise ValueError("Not a valid event.") from e
