"""What one chat sends and picks: the user's message, the pickers' choices, the agent mode, and the frames of one reply."""

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
)

from sillytherin_agent.agent.models import ReplyInterruptionReason
from sillytherin_agent.features.llm_provider.models import ModelSelection  # noqa: F401 - lives with the picks file now; chat code and tests still import it from here
from sillytherin_agent.shared.wire import (
    MAX_ID_CHARS,
    MAX_MESSAGE_CHARS,
    PageEvent,
    ServerEvent,
)

AgentMode = Literal["manual", "auto", "free"]

DEFAULT_AGENT_MODE: AgentMode = "auto"


@dataclass(frozen=True)
class UserMessage:
    """What the user sent, with the picker choices that came with it."""

    text: str
    model: str  # wire id from the Model picker ("" = nothing picked); refused unless it is offered
    effort: str  # level from the Effort picker; kept only if it is offered
    agent_mode: AgentMode = DEFAULT_AGENT_MODE


@dataclass(frozen=True)
class PickerChoices:
    """Everything the pickers may offer: model id -> label and effort level -> label."""

    models: dict[str, str]
    levels: dict[str, str]
    model_groups: dict[str, str] = field(
        default_factory=dict
    )  # model id -> the provider heading it is listed under
    notes: dict[str, str] = field(
        default_factory=dict
    )  # provider heading -> why its models are missing
    model_details: dict[str, str] = field(
        default_factory=dict
    )  # model id -> "thinks · tools" etc.
    model_effort_levels: dict[str, tuple[str, ...]] = field(
        default_factory=dict
    )  # model id -> its Effort levels


# ---- page to server


class ChatSend(PageEvent):
    """You sent a message, with the pickers' current choices."""

    type: Literal["chat.send"]
    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    model: str = Field(max_length=200)
    effort: str = Field(max_length=MAX_ID_CHARS)


class AgentModeSet(PageEvent):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    type: Literal["agent_mode.set"]
    mode: AgentMode


class ChatDelete(PageEvent):
    """You confirmed deleting a saved chat; `workspace_id` is the group the row sits in."""

    type: Literal["chat.delete"]
    chat_id: str = Field(min_length=1, max_length=MAX_ID_CHARS)
    workspace_id: str = Field(min_length=1, max_length=MAX_ID_CHARS)


class ChatStop(PageEvent):
    """The Stop button."""

    type: Literal["chat.stop"]


class SettingsUpdate(PageEvent):
    """A Settings switch changed; values apply right away."""

    type: Literal["settings.update"]
    values: dict[str, bool]


class AskAnswer(PageEvent):
    """You clicked a choice under a prompt."""

    type: Literal["ask.answer"]
    ask_id: str = Field(min_length=1, max_length=MAX_ID_CHARS)
    choice: str = Field(min_length=1, max_length=MAX_ID_CHARS)


class ChatHistoryBefore(PageEvent):
    """Scrolled to the top of a reopened chat: send the messages older than `before_index`."""

    type: Literal["chat.history.before"]
    before_index: int = Field(ge=0)


# ---- server to page: one reply


class ReplyContentFields(BaseModel):
    text: str
    interruption_reason: ReplyInterruptionReason | None = Field(
        default=None,
        description="Marks a partial answer that ended with a provider relay error.",
    )

    @model_serializer(mode="wrap")
    def serialize_reply_content(
        self, serialize: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        fields = serialize(self)
        if self.interruption_reason is None:
            fields.pop("interruption_reason", None)
        for optional in ("group", "index"):  # only a reopened chat's lines carry these
            if fields.get(optional) is None:
                fields.pop(optional, None)
        return fields


class ToolStepLine(BaseModel):
    """One finished work step of a saved reply, as the live step showed it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    title: str
    output: str


class WorkGroupLine(BaseModel):
    """The work behind a saved reply: thinking and tool steps, built from its stored tool rows."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    label: str | None = None
    thinking: str = ""
    steps: list[ToolStepLine] = Field(default_factory=list)


class ChatLine(ReplyContentFields):
    """One message already in the chat, so a reconnected page can redraw it."""

    model_config = ConfigDict(frozen=True)

    role: Literal[
        "user", "assistant", "notice"
    ]  # a notice is a line such as "Switched to …": shown, never sent to a model
    index: int | None = Field(
        default=None,
        ge=0,
        description="Position among the chat's visible messages; the paging cursor.",
    )
    group: WorkGroupLine | None = Field(
        default=None,
        description="The saved reply's work steps, when the chat is reopened.",
    )


class ModelSwitched(ServerEvent):
    """This message goes to another model than the chat's last one; sent before the reply starts."""

    type: Literal["model.switched"] = "model.switched"
    text: str = Field(
        max_length=300,
        description="'Switched to <model> (<provider>)'; also saved in the chat as a notice line.",
    )


class ReplyStarted(ServerEvent):
    type: Literal["reply.started"] = "reply.started"
    message_id: str


class ReplyDelta(ServerEvent):
    type: Literal["reply.delta"] = "reply.delta"
    message_id: str
    text: str


class ReplyEnded(ServerEvent, ReplyContentFields):
    """The reply's final text, including a partial answer after Stop or an "Error: …" text."""

    type: Literal["reply.ended"] = "reply.ended"
    message_id: str


class GroupLabel(ServerEvent):
    """The reply's work group shows what is happening now."""

    type: Literal["group.label"] = "group.label"
    message_id: str
    label: str


class GroupDone(ServerEvent):
    """The work group's summary, such as "4 steps · 12s"."""

    type: Literal["group.done"] = "group.done"
    message_id: str
    label: str


class ThinkingDelta(ServerEvent):
    type: Literal["thinking.delta"] = "thinking.delta"
    message_id: str
    text: str


class StepDone(ServerEvent):
    type: Literal["step.done"] = "step.done"
    message_id: str
    title: str
    output: str
