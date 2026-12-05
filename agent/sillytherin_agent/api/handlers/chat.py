"""Handle chat events and coordinate the reply with history persistence."""

import asyncio
import logging
import secrets
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from sillytherin_agent.agent.context import current_chat
from sillytherin_agent.api.browser_views import SocketAnswerView, SocketProgressView
from sillytherin_agent.api.frames import NotebookResult
from sillytherin_agent.api.handlers.datasets import apply_kaggle_switch
from sillytherin_agent.api.pushes import push_chat_groups
from sillytherin_agent.api.session_frames import (
    AgentModeChanged,
    ChatHistoryPage,
    Toast,
)
from sillytherin_agent.api.sessions import (
    CHAT_ID_BYTES,
    OpenChat,
    announce_activity,
    refuse,
)
from sillytherin_agent.features.chat.rules import history_page
from sillytherin_agent.features.chat.schemas import (
    AgentModeSet,
    AskAnswer,
    ChatDelete,
    ChatHistoryBefore,
    ChatSend,
    ChatStop,
    ReplyEnded,
    ReplyStarted,
    SettingsUpdate,
    UserMessage,
)
from sillytherin_agent.features.chat.service.session_init import (
    FLUSHED_KEY,
    SETTINGS_KEY,
    WORK_KEY,
    feature_toggles,
    history_of,
    switches_for,
)
from sillytherin_agent.features.chat.service.turn import TurnViews
from sillytherin_agent.features.chat.service.work_steps import attach_work
from sillytherin_agent.features.chat_history.rules import stored_entries
from sillytherin_agent.features.chat_history.service import ChatDeleteFailed
from sillytherin_agent.features.llm_provider.constants import NO_MODEL_REPLY
from sillytherin_agent.features.projects.service import session_project
from sillytherin_agent.shared.wire import EventError, PageEvent

log = logging.getLogger(__name__)
DELETE_FAILED_WARNING = "Couldn't delete this chat. Try again."
SAVE_WARNING = (
    "This chat couldn't be saved, so it won't be in the list after a restart."
)


async def in_chat(chat: OpenChat, work: Awaitable[None]) -> None:
    """Run `work` as this chat's task, so tools deep inside find their chat."""
    current_chat.set(chat.context)
    await work


async def summarise_and_rename(chat: OpenChat, first_message: str, model: str) -> None:
    if chat.chat_history is None:
        return
    try:
        await chat.chat_history.summarise_and_rename(
            chat.session_id, first_message, model
        )
    finally:
        if chat.chat_lists is not None:
            chat.chat_lists.finish_naming(chat.session_id)
        await push_chat_groups(chat)


async def persist_first_message(chat: OpenChat, text: str, model: str) -> None:
    if chat.chat_history is None or chat.is_saved:
        return
    workspace_id = session_project(chat.state, chat.panel_actions.notebook.root)
    if not chat.chat_history.start_chat(workspace_id, chat.session_id, text):
        await chat.outbox.send(Toast(kind="warning", text=SAVE_WARNING))
        return
    chat.is_saved = True
    if chat.chat_history.has_title_writer and chat.chat_lists is not None:
        chat.chat_lists.start_naming(chat.session_id)
    await push_chat_groups(chat)
    if chat.chat_history.has_title_writer:
        task = asyncio.create_task(summarise_and_rename(chat, text, model))
        chat.background_tasks.add(task)
        task.add_done_callback(chat.background_tasks.discard)


async def run_and_save_turn(
    chat: OpenChat, message: UserMessage, views: TurnViews, turn_start: int
) -> None:
    try:
        await chat.run_reply(chat.state, message, views)
    finally:
        await save_finished_turn(chat, turn_start)
        chat.running_message_id = None
        log.debug(
            "chat %s: reply ended (page attached=%s)",
            chat.session_id[:8],
            chat.outbox.has_socket,
        )
        await announce_activity(
            chat, "idle"
        )  # every end: finished, failed, stopped, a failed save, an unsaved chat
        if chat.close_when_done and chat.on_turn_finished is not None:
            chat.on_turn_finished(chat.session_id)


async def save_finished_turn(chat: OpenChat, turn_start: int) -> None:
    if not chat.is_saved or chat.chat_history is None or chat.state.get(FLUSHED_KEY):
        return  # a shutdown already saved this reply's finished steps; saving again would overwrite them
    entries = attach_work(
        stored_entries(history_of(chat.state))[turn_start:], chat.state.get(WORK_KEY)
    )
    chat.state.set(WORK_KEY, None)
    try:
        if chat.chat_history.save_turn(chat.session_id, turn_start, entries):
            await push_chat_groups(chat)
            return
    except (SQLAlchemyError, OSError) as error:
        log.warning("Couldn't refresh saved chat groups (%s)", type(error).__name__)
    await chat.outbox.send(Toast(kind="warning", text=SAVE_WARNING))


async def model_is_offered(chat: OpenChat, wire_id: str) -> bool:
    """Whether the message names a model the Model list offers; an app without providers accepts what it always did."""
    llm = chat.panel_actions.llm_provider
    if llm is None:
        return True
    await llm.catalog()
    return llm.offers(wire_id)


async def refuse_without_model(chat: OpenChat) -> None:
    """Nothing is sent to any provider and nothing is saved: the chat only says to choose a model."""
    message_id = secrets.token_urlsafe(CHAT_ID_BYTES)
    await chat.outbox.send(ReplyStarted(message_id=message_id))
    await chat.outbox.send(ReplyEnded(message_id=message_id, text=NO_MODEL_REPLY))


async def on_chat_send(chat: OpenChat, event: ChatSend) -> None:
    if chat.is_replying():
        await refuse(
            chat, EventError.BUSY, "Wait for the reply to finish, or press Stop."
        )
        return
    if not await model_is_offered(chat, event.model):
        await refuse_without_model(chat)
        return
    turn_start = len(stored_entries(history_of(chat.state)))
    log.debug("chat %s: reply started", chat.session_id[:8])
    if chat.is_saved:
        await announce_activity(chat, "replying")
    elif chat.chat_lists is not None:
        chat.chat_lists.set_activity(
            chat.session_id, "replying"
        )  # a new chat has no row yet; saving it pushes the list
    await persist_first_message(chat, event.text, event.model)
    message_id = secrets.token_urlsafe(CHAT_ID_BYTES)
    chat.running_message_id = message_id
    views = TurnViews(
        answer=SocketAnswerView(chat.outbox, message_id),
        progress=SocketProgressView(chat.outbox, message_id),
        asker=chat.asker,
        settings=chat.workspace_binding.settings,
    )
    message = UserMessage(
        text=event.text,
        model=event.model,
        effort=event.effort,
        agent_mode=chat.agent_mode,
    )
    chat.turn = asyncio.create_task(
        in_chat(chat, run_and_save_turn(chat, message, views, turn_start))
    )


async def on_agent_mode_set(chat: OpenChat, event: AgentModeSet) -> None:
    chat.agent_mode = event.mode
    await chat.outbox.send(AgentModeChanged(mode=chat.agent_mode))


async def on_chat_stop(chat: OpenChat, event: ChatStop) -> None:
    if chat.is_replying():
        chat.turn.cancel()  # the turn keeps its partial answer and sends it as reply.ended


async def on_settings_update(chat: OpenChat, event: SettingsUpdate) -> None:
    switches = await switches_for(
        chat.state,
        chat.panel_actions.kaggle_account.status(),
        chat.panel_actions.llm_provider,
    )
    changeable = {switch.id for switch in switches if not switch.disabled}
    previous = feature_toggles(chat.state)
    updated = {
        **previous,
        **{key: value for key, value in event.values.items() if key in changeable},
    }
    chat.state.set(SETTINGS_KEY, updated)
    await apply_kaggle_switch(
        chat.panel_actions, previous, updated, chat.workspace_binding
    )


async def on_ask_answer(chat: OpenChat, event: AskAnswer) -> None:
    outcome = chat.prompts.answer(event.ask_id, event.choice)
    if outcome == "unknown":
        await refuse(chat, EventError.UNKNOWN_ASK, "That question is no longer open.")
    elif outcome == "unoffered":
        await refuse(chat, EventError.BAD_EVENT, "Not one of the offered choices.")


async def on_notebook_result(chat: OpenChat, event: NotebookResult) -> None:
    """The page's answer to a request of the agent; only a chat that asked for the page notebook has anyone waiting."""
    if chat.page_bridge is None or not chat.page_bridge.answer(
        event.request_id, event.ok, event.result, event.error
    ):
        await refuse(
            chat,
            EventError.BAD_EVENT,
            "No notebook request is waiting for that answer.",
        )


async def on_history_before(chat: OpenChat, event: ChatHistoryBefore) -> None:
    """Send the next older page of this chat's messages (at most HISTORY_PAGE_SIZE) as a ChatHistoryPage."""
    messages, has_more_before = history_page(history_of(chat.state), event.before_index)
    await chat.outbox.send(
        ChatHistoryPage(messages=messages, has_more_before=has_more_before)
    )


async def on_chat_delete(chat: OpenChat, event: ChatDelete) -> None:
    """Delete a saved chat of the named workspace; a missing chat or a wrong workspace only refreshes the list."""
    if chat.chat_history is None:
        return
    try:
        removed = chat.chat_history.delete_chat(event.workspace_id, event.chat_id)
    except ChatDeleteFailed:
        await chat.outbox.send(Toast(kind="warning", text=DELETE_FAILED_WARNING))
        return
    await push_chat_groups(
        chat
    )  # before the chat leaves memory, so the tab showing it gets the list too
    if removed:
        log.info("chat %s deleted", event.chat_id[:8])
        if chat.discard_chat is not None:
            await chat.discard_chat(event.chat_id, chat.session_id)


EventHandler = Callable[[OpenChat, Any], Awaitable[None]]

# One handler per chat event; a new chat event adds an entry here
PAGE_EVENT_HANDLERS: dict[type[PageEvent], EventHandler] = {
    ChatSend: on_chat_send,
    AgentModeSet: on_agent_mode_set,
    ChatStop: on_chat_stop,
    SettingsUpdate: on_settings_update,
    AskAnswer: on_ask_answer,
    ChatHistoryBefore: on_history_before,
    ChatDelete: on_chat_delete,
    NotebookResult: on_notebook_result,
}
