"""One chat turn: the user's message in, the model's streamed answer and tool steps out."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.graph.state import CompiledStateGraph

from sillytherin_agent import config
from sillytherin_agent.agent.client import (
    build_chat_model,
    build_connection_model,
    is_openrouter_relay_failure,
)
from sillytherin_agent.agent.history import NOTICE_ROLE, from_langchain, to_langchain
from sillytherin_agent.agent.middleware.model_tool_calls import (
    GuardModelToolCalls,
    ToolArgumentStream,
)
from sillytherin_agent.agent.middleware.round_limit import RoundLimit
from sillytherin_agent.agent.middleware.tool_error_boundary import ToolErrorBoundary
from sillytherin_agent.agent.models import (
    LlmConnection,
    ModelRequest,
    ReplyInterruptionReason,
)
from sillytherin_agent.agent.ports import (
    AnswerView,
    ChatState,
    ProgressView,
    SettingsView,
    UserPromptPort,
)
from sillytherin_agent.agent.progress import Progress
from sillytherin_agent.agent.stream import stream_agent
from sillytherin_agent.features.chat.rules import (
    EFFORT_MODE_ID,
    MODEL_MODE_ID,
    read_model_selection,
    reasoning_body,
    usable_settings,
)
from sillytherin_agent.features.chat.schemas import ModelSelection, UserMessage
from sillytherin_agent.features.chat.service.session_init import (
    FLUSHED_KEY,
    HISTORY_KEY,
    IN_FLIGHT_KEY,
    PICKS_KEY,
    WORK_KEY,
    abilities_of,
    current_selection,
    feature_toggles,
    follow_model_change,
    picker_choices,
)
from sillytherin_agent.features.chat.service.work_steps import InFlightTurn, record_work
from sillytherin_agent.features.kaggle.models import KaggleAccountStatus
from sillytherin_agent.features.llm_provider.rules import switch_notice
from sillytherin_agent.features.llm_provider.service import LlmProviderService
from sillytherin_agent.features.projects.constants import (
    DEFAULT_PROJECT_ID,
    PROJECT_KEY,
)
from sillytherin_agent.features.provider_keys.constants import NO_KEY_REPLY
from sillytherin_agent.features.provider_keys.exceptions import (
    describe_provider_failure,
    no_key_reply,
)
from sillytherin_agent.features.provider_keys.rules import hide_key
from sillytherin_agent.shared.ui import FeatureToggles

EMPTY_ANSWER = "(The model returned an empty response.)"
OPENROUTER_RELAY_NOTICE = "OpenRouter couldn’t route this request. Try sending your message again in a moment."
log = logging.getLogger("uvicorn.error").getChild("turn")


@dataclass(frozen=True)
class TurnViews:
    """Where one turn shows its work."""

    answer: AnswerView
    progress: ProgressView
    asker: UserPromptPort  # Run / Skip style prompts from the tools
    settings: SettingsView  # re-sent when the message switches to another model


TurnRunner = Callable[[ChatState, UserMessage, TurnViews], Awaitable[None]]


def keep_streamed_text(_added: list[BaseMessage]) -> str | None:
    """The default: the answer is the text the model streamed."""


@dataclass(frozen=True)
class TurnServices:
    """What a turn needs from the app, all handed in by `bootstrap.py`."""

    take_notes: Callable[
        [str], str | None
    ]  # background download notes for a chat, told to the model once
    kaggle_status: Callable[[], KaggleAccountStatus]
    select_tools: Callable[[FeatureToggles], list[BaseTool]]
    tool_context_for: Callable[
        [ChatState], object
    ]  # what the tools read from `runtime.context` during this message
    tool_context_type: type  # the class of that context, for LangGraph
    openrouter_key: Callable[
        [], str | None
    ]  # the saved OpenRouter key, asked once per message; None = no key yet
    step_title_for: Callable[[str, dict], str]  # the progress title of one tool call
    llm: LlmProviderService | None = (
        None  # the model list, the remembered pick and each model's connection
    )
    project_for: Callable[[ChatState], str] = lambda chat: str(
        chat.get(PROJECT_KEY) or DEFAULT_PROJECT_ID
    )  # the chat's workspace id
    agent_middleware: tuple[
        AgentMiddleware, ...
    ] = ()  # rules of the app's tools, such as the notebook's
    reply_override: Callable[[list[BaseMessage]], str | None] = (
        keep_streamed_text  # a fixed reply instead of the streamed text
    )


class MissingProviderKey(Exception):
    """No OpenRouter key is saved yet: the reply says where to add one and no model is called."""


class TurnOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


def ignore_turn_outcome(_outcome: TurnOutcome) -> None:
    """Default completion listener for callers that only need the reply."""


def ignore_chat_length(_messages: int) -> None:
    """Default listener for callers that do not trace how many messages a reply sends."""


@dataclass(frozen=True)
class TurnHooks:
    callbacks: tuple[BaseCallbackHandler, ...] = ()
    middleware: tuple[AgentMiddleware, ...] = ()
    on_completion: Callable[[TurnOutcome], None] = ignore_turn_outcome
    on_chat_length: Callable[[int], None] = (
        ignore_chat_length  # told once per message how many entries the model is given
    )


class CollectedAnswer:
    """Streams to the chat and keeps the text, so a stopped turn still knows what it wrote."""

    def __init__(self, view: AnswerView) -> None:
        self.view = view
        self.text = ""

    async def stream(self, text: str) -> None:
        self.text += text
        await self.view.stream(text)

    async def finish(self, text: str) -> None:
        await self.view.finish(text)


def describe_openrouter_relay_failure(
    streamed_text: str,
) -> tuple[str, ReplyInterruptionReason | None]:
    if streamed_text:
        return streamed_text, "openrouter_relay_failed"
    return OPENROUTER_RELAY_NOTICE, None


async def run_turn(
    chat: ChatState,
    message: UserMessage,
    views: TurnViews,
    *,
    services: TurnServices,
    hooks: TurnHooks | None = None,
) -> None:
    """Answer one message with the agent, which calls tools round by round up to the round limit.

    The chat's history gains the message and the answer; a turn that fails or is
    stopped keeps none of its half-finished tool messages.
    """
    hooks = hooks or TurnHooks()
    history: list = chat.get(HISTORY_KEY)
    picks = await apply_picks(chat, message, views.settings, services)
    history.append({"role": "user", "content": message.text})
    turn_start = len(history)
    request = await model_request(chat, picks, services.select_tools, services.llm)
    connection = services.llm.connection_for(picks.model) if services.llm else None
    # Background downloads that finished since the last turn: told to the model once, never kept in history
    note = services.take_notes(chat.session_id)
    turn_notes = [{"role": "system", "content": note}] if note else []
    sent_messages = len(history) + len(turn_notes)
    log.info(
        "chat_context messages=%d", sent_messages
    )  # a number only: no message text, chat id or model id
    hooks.on_chat_length(sent_messages)
    answer = CollectedAnswer(views.answer)
    progress = Progress(views.progress)
    tool_arguments = ToolArgumentStream()
    outcome = TurnOutcome.SUCCEEDED
    interruption_reason: ReplyInterruptionReason | None = None
    tool_rows: list[dict] = []
    added: list[BaseMessage] = []
    in_flight = InFlightTurn(progress, lambda: answer.text, services.step_title_for)
    chat.set(IN_FLIGHT_KEY, in_flight)
    chat.set(FLUSHED_KEY, False)
    api_key = connection.api_key if connection else services.openrouter_key()
    try:
        if api_key is None:
            raise MissingProviderKey
        agent = build_agent(
            request,
            tool_arguments,
            services,
            api_key,
            connection,
            extra_middleware=hooks.middleware,
        )
        added = await stream_agent(
            agent,
            to_langchain(history + turn_notes),
            answer,
            progress,
            tool_arguments,
            services.tool_context_for(chat),
            step_title_for=services.step_title_for,
            extra_callbacks=hooks.callbacks,
            on_added=in_flight.observe,
        )
        tool_rows = from_langchain(tool_round_messages(added))
        history.extend(tool_rows)
        final_text = services.reply_override(added) or answer.text
    except asyncio.CancelledError:
        # Stop: keep what was written, drop the half-finished tool turns
        outcome = TurnOutcome.CANCELLED
        del history[turn_start:]
        final_text = answer.text
    except MissingProviderKey:
        outcome = TurnOutcome.FAILED
        del history[turn_start:]
        final_text = (
            no_key_reply(services.llm.label_of(picks.model))
            if services.llm
            else NO_KEY_REPLY
        )
    except Exception as error:  # noqa: BLE001 - any model or tool failure ends the turn with its reason
        outcome = TurnOutcome.FAILED
        del history[turn_start:]
        if is_openrouter_relay_failure(error):
            log.warning(
                "OpenRouter chat request failed reason=relay_failed http_status=400"
            )
            final_text, interruption_reason = describe_openrouter_relay_failure(
                answer.text
            )
        elif services.llm and (failure := provider_failure(error)) is not None:
            log.warning(
                "%s chat request failed http_status=%s",
                picks.model.split(":")[0],
                failure[0],
            )  # no model id after the prefix, no text
            final_text = describe_provider_failure(
                services.llm.label_of(picks.model), failure[0]
            )
        else:
            final_text = f"Error: {hide_key(str(error), api_key)}"
    finally:
        await progress.finish()
        chat.set(IN_FLIGHT_KEY, None)
    # What a reopened chat needs to redraw this reply's work; the saver attaches it, the history stays plain
    chat.set(
        WORK_KEY,
        record_work(tool_rows, added, services.step_title_for, progress)
        if outcome is TurnOutcome.SUCCEEDED
        else None,
    )
    final_text = final_text or EMPTY_ANSWER
    assistant_message = {"role": "assistant", "content": final_text}
    if interruption_reason is None:
        await views.answer.finish(final_text)
    else:
        await views.answer.finish(final_text, interruption_reason=interruption_reason)
        assistant_message["interruption_reason"] = interruption_reason
    history.append(assistant_message)
    hooks.on_completion(outcome)


async def apply_picks(
    chat: ChatState,
    message: UserMessage,
    settings_view: SettingsView,
    services: TurnServices,
) -> ModelSelection:
    """The message's picks become the chat's; a new model re-sends the pickers and Settings.

    With providers: the pick is remembered for the workspace, and a chat that already has messages gets a
    "Switched to …" line (saved in its history, and shown first) when the model changes.
    """
    llm = services.llm
    previous = current_selection(chat)
    sent = {MODEL_MODE_ID: message.model, EFFORT_MODE_ID: message.effort}
    picks = read_model_selection(sent, await picker_choices(llm), previous)
    chat.set(PICKS_KEY, picks)
    if llm is not None:
        llm.remember(services.project_for(chat), picks)
        history = chat.get(HISTORY_KEY)
        has_earlier_messages = any(
            entry.get("role") in ("user", "assistant") for entry in history
        )
        if previous.model and picks.model != previous.model and has_earlier_messages:
            text = switch_notice(
                llm_model_name(picks.model, llm), llm.label_of(picks.model)
            )
            history.append({"role": NOTICE_ROLE, "content": text})
            await settings_view.show_model_switched(text)
    if picks.model != previous.model:
        await follow_model_change(chat, settings_view, services.kaggle_status(), llm)
    return picks


def llm_model_name(wire_id: str, llm: LlmProviderService) -> str:
    """The name shown for a picked model: its bare id (OpenAI) or the name OpenRouter lists."""
    return llm.name_of(wire_id)


def provider_failure(error: Exception) -> tuple[int | None] | None:
    """(HTTP status or None) when a provider call failed: it answered an error, or could not be reached; else None."""
    status = getattr(error, "status_code", None)
    if isinstance(status, int):
        return (status,)
    lineage = {kind.__name__ for kind in type(error).__mro__}
    if lineage & {"TransportError", "APIConnectionError", "TimeoutException"}:
        return (None,)
    return None


async def model_request(
    chat: ChatState,
    picks: ModelSelection,
    select_tools: Callable[[FeatureToggles], list[BaseTool]],
    llm: LlmProviderService | None = None,
) -> ModelRequest:
    params = await abilities_of(picks.model, llm)
    settings = usable_settings(feature_toggles(chat), params)
    thinking = reasoning_body(
        effort=picks.effort,
        show_thinking=settings.get("show_thinking", True),
        can_reason="reasoning" in params,
        kind=llm.kind_of(picks.model) if llm else "openrouter",
    )
    connection = llm.connection_for(picks.model) if llm else None
    return ModelRequest(
        model=connection.model if connection else picks.model,
        tools=select_tools(settings),
        thinking=thinking,
        connection=connection,
    )


def build_agent(
    request: ModelRequest,
    tool_arguments: ToolArgumentStream,
    services: TurnServices,
    api_key: str,
    connection: LlmConnection | None = None,
    *,
    extra_middleware: tuple[AgentMiddleware, ...] = (),
) -> CompiledStateGraph:
    max_tool_rounds = config.settings().tool_max_rounds
    middleware = [
        RoundLimit(max_tool_rounds),
        GuardModelToolCalls(tool_arguments, max_tool_rounds),
        ToolErrorBoundary(),
        *services.agent_middleware,
    ]
    return create_agent(
        chat_model_for(request, api_key, connection),
        tools=request.tools,
        middleware=[*extra_middleware, *middleware],
        context_schema=services.tool_context_type,
    )


def chat_model_for(
    request: ModelRequest, api_key: str, connection: LlmConnection | None
) -> BaseChatModel:
    """OpenRouter's own client for OpenRouter (and for an app without providers), the OpenAI-style client for the others."""
    if connection is None or connection.kind == "openrouter":
        return build_chat_model(request, api_key)
    return build_connection_model(request, connection)


def tool_round_messages(added: list[BaseMessage]) -> list[BaseMessage]:
    """The tool calls and their results; the answer itself is stored as the full streamed text."""
    return [
        m
        for m in added
        if isinstance(m, ToolMessage) or (isinstance(m, AIMessage) and m.tool_calls)
    ]
