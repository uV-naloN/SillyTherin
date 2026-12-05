"""Open and resume chat sessions across WebSocket connections."""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from fastapi import WebSocket, WebSocketDisconnect

from sillytherin_agent.agent.context import ChatContext
from sillytherin_agent.api.browser_views import (
    AnswerWaitScope,
    InMemoryChatState,
    OpenPrompts,
    SocketChatPoster,
    SocketPanelSink,
    SocketSettingsView,
    SocketSignInPopup,
    SocketToaster,
    WebSocketPromptAdapter,
)
from sillytherin_agent.api.pushes import (
    ChatListRegistry,
    SessionWorkspaceLink,
    push_chat_groups,
    to_group_views,
)
from sillytherin_agent.api.session_frames import ChatDeleted, ErrorEvent, RunningReply
from sillytherin_agent.features.chat.schemas import DEFAULT_AGENT_MODE, AgentMode
from sillytherin_agent.features.chat.service.session_init import (
    FLUSHED_KEY,
    IN_FLIGHT_KEY,
    history_of,
    start_chat_values,
)
from sillytherin_agent.features.chat.service.turn import TurnRunner
from sillytherin_agent.features.chat.service.work_steps import (
    InFlightTurn,
    interrupted_turn,
    running_work,
)
from sillytherin_agent.features.chat_history.models import SavedChat
from sillytherin_agent.features.chat_history.rules import stored_entries
from sillytherin_agent.features.chat_history.schemas import ChatActivity, ChatGroupView
from sillytherin_agent.features.chat_history.service import ChatHistoryService
from sillytherin_agent.features.kaggle.models import KaggleImportSelection
from sillytherin_agent.features.projects.service import set_active_project
from sillytherin_agent.shared.wire import EventError, ServerEvent

if TYPE_CHECKING:
    from sillytherin_agent.api.dispatch import PanelActions
    from sillytherin_agent.api.page_bridge import PageBridge


# A tab that drops its socket (sleep, Wi-Fi blip) can reconnect to the same chat within this time;
# after it, the chat and its messages are deleted from memory
RECONNECT_GRACE_SECONDS = 120
CHAT_ID_BYTES = 16
log = logging.getLogger(__name__)


def short(session_id: str) -> str:
    return session_id[:8]


class ChatOutbox:
    """Sends a chat's events to whichever socket it has now; while it has none, events are dropped."""

    def __init__(self) -> None:
        self._socket: WebSocket | None = None
        self.dropped = 0  # events the reply wrote while no page was looking

    def attach(self, socket: WebSocket) -> None:
        if self.dropped:
            log.debug(
                "outbox: page attached after %d events were dropped; the page catches up from running_reply",
                self.dropped,
            )
            self.dropped = 0
        self._socket = socket

    def release(self) -> None:
        """Let go of the page that was looking at this chat, whichever socket it is."""
        self._socket = None

    def is_attached(self, socket: WebSocket) -> bool:
        return self._socket is socket

    def detach(self, socket: WebSocket) -> None:
        if self._socket is socket:
            self._socket = None

    @property
    def has_socket(self) -> bool:
        """A page is looking at this chat right now."""
        return self._socket is not None

    async def send(self, event: ServerEvent) -> None:
        await self.try_send(event)

    async def try_send(self, event: ServerEvent) -> bool:
        socket = self._socket
        if socket is None:
            self.dropped += 1
            if self.dropped == 1 or self.dropped % 50 == 0:
                log.debug(
                    "outbox: no page attached, dropping %s (dropped so far: %d)",
                    getattr(event, "type", type(event).__name__),
                    self.dropped,
                )
            return False
        try:
            await socket.send_text(event.model_dump_json())
            return True
        except (WebSocketDisconnect, RuntimeError):
            self.detach(socket)  # the tab closed mid-send
            return False


@dataclass
class KaggleSocketSelections:
    """Verified refs and pending actions for one socket, never its resumed chat."""

    account_generation: int = -1
    listing_generation: int = 0
    owned_refs: frozenset[str] = frozenset()
    pending: set[KaggleImportSelection] = field(default_factory=set)
    tasks: set[asyncio.Task[None]] = field(default_factory=set)

    def cancel(self) -> None:
        for task in self.tasks:
            task.cancel()


@dataclass
class OpenChat:
    """A chat that lives while its tab is open, or for the grace period after its socket drops."""

    state: InMemoryChatState
    outbox: ChatOutbox
    prompts: OpenPrompts
    workspace_binding: SessionWorkspaceLink
    panel_actions: PanelActions
    asker: WebSocketPromptAdapter
    run_reply: TurnRunner
    chat_history: ChatHistoryService | None = None
    chat_lists: ChatListRegistry | None = None
    background_tasks: set[asyncio.Task[None]] = field(default_factory=set)
    on_turn_finished: Callable[[str], None] | None = None
    turn: asyncio.Task[None] | None = None  # the reply being written, if any
    tasks: set[asyncio.Task[None]] = field(
        default_factory=set
    )  # panel actions still running
    kaggle: KaggleSocketSelections = field(default_factory=KaggleSocketSelections)
    agent_mode: AgentMode = DEFAULT_AGENT_MODE
    is_saved: bool = False
    close_when_done: bool = False
    discard_chat: Callable[[str, str], Awaitable[None]] | None = None
    page_bridge: PageBridge | None = (
        None  # set when this chat works on the notebook open in JupyterLab
    )
    running_message_id: str | None = (
        None  # CH-4: the id the running reply streams with, so a returning page can continue it
    )

    def reset_kaggle_socket(self) -> None:
        self.kaggle.cancel()
        self.kaggle = KaggleSocketSelections()

    @property
    def session_id(self) -> str:
        return self.state.session_id

    @property
    def context(self) -> ChatContext:
        return ChatContext(self.state, self.asker, self.workspace_binding.toaster)

    def is_replying(self) -> bool:
        return self.turn is not None and not self.turn.done()


def new_open_chat(
    panel_actions: PanelActions,
    run_reply: TurnRunner,
    answer_wait: AnswerWaitScope,
    *,
    chat_history: ChatHistoryService | None = None,
    chat_lists: ChatListRegistry | None = None,
    on_turn_finished: Callable[[str], None] | None = None,
    discard_chat: Callable[[str, str], Awaitable[None]] | None = None,
    session_id: str | None = None,
) -> OpenChat:
    state = InMemoryChatState(session_id or secrets.token_urlsafe(CHAT_ID_BYTES))
    outbox = ChatOutbox()
    prompts = OpenPrompts()
    workspace_binding = SessionWorkspaceLink(
        state=state,
        poster=SocketChatPoster(outbox),
        settings=SocketSettingsView(outbox),
        toaster=SocketToaster(outbox),
        panel=SocketPanelSink(outbox),
        popup=SocketSignInPopup(outbox),
    )

    async def on_waiting_changed(is_waiting: bool) -> None:
        """A question needs the customer (or was answered): the list shows it for a reply that is running."""
        if (
            chat.is_replying()
        ):  # a prompt outside a reply (a Kaggle download card) does not mark the chat
            await announce_activity(chat, "waiting" if is_waiting else "replying")

    chat = OpenChat(
        state=state,
        outbox=outbox,
        prompts=prompts,
        workspace_binding=workspace_binding,
        panel_actions=panel_actions,
        asker=WebSocketPromptAdapter(
            outbox,
            prompts,
            answer_wait=answer_wait,
            is_viewed=lambda: outbox.has_socket,
            on_waiting_changed=on_waiting_changed,
        ),
        run_reply=run_reply,
        chat_history=chat_history,
        chat_lists=chat_lists,
        on_turn_finished=on_turn_finished,
        discard_chat=discard_chat,
    )
    return chat


class ChatSessions:
    """Every open chat by id, so a reconnect finds its chat."""

    def __init__(
        self,
        panel_actions: PanelActions,
        run_reply: TurnRunner,
        *,
        grace_seconds: float = RECONNECT_GRACE_SECONDS,
        answer_wait: AnswerWaitScope = nullcontext,
        chat_history: ChatHistoryService | None = None,
        chat_lists: ChatListRegistry | None = None,
    ) -> None:
        self.grace_seconds = grace_seconds
        self._chats: dict[str, OpenChat] = {}
        self._closers: dict[str, asyncio.TimerHandle] = {}
        self._panel_actions = panel_actions
        self._run_reply = run_reply
        self._answer_wait = answer_wait
        self._chat_history = chat_history
        self._chat_lists = chat_lists

    def open_new(self) -> OpenChat:
        chat = new_open_chat(
            self._panel_actions,
            self._run_reply,
            self._answer_wait,
            chat_history=self._chat_history,
            chat_lists=self._chat_lists,
            on_turn_finished=self._finish_deferred_close,
            discard_chat=self.discard_chat,
        )
        self._chats[chat.session_id] = chat
        return chat

    def resume(self, session_id: str) -> OpenChat | None:
        """The chat if it is still open or within its grace period; None after a restart or timeout."""
        closer = self._closers.pop(session_id, None)
        if closer is not None:
            closer.cancel()
        return self._chats.get(session_id)

    def open_saved(self, saved: SavedChat) -> OpenChat:
        """The chat for a saved conversation: the one already open in memory (this or another tab), else a new one with its history restored."""
        existing = self.resume(
            saved.chat_id
        )  # also cancels the grace-period close of a chat whose tab dropped
        if existing is not None:
            return existing
        chat = new_open_chat(
            self._panel_actions,
            self._run_reply,
            self._answer_wait,
            chat_history=self._chat_history,
            chat_lists=self._chat_lists,
            on_turn_finished=self._finish_deferred_close,
            discard_chat=self.discard_chat,
            session_id=saved.chat_id,
        )
        start_chat_values(chat.state, self._panel_actions.llm_provider)
        history_of(chat.state).extend(dict(entry) for entry in saved.entries)
        set_active_project(chat.state, saved.workspace_id)
        chat.is_saved = True  # its row exists, so the next message adds to it instead of starting a chat
        self._chats[chat.session_id] = chat
        return chat

    def load_saved(self, workspace_id: str, chat_id: str) -> SavedChat | None:
        """The saved chat if it exists in this workspace, else None (the same answer for a missing id and another workspace's)."""
        if self._chat_history is None:
            return None
        return self._chat_history.load_chat(workspace_id, chat_id)

    def chat_groups(self) -> list[ChatGroupView]:
        """The sidebar list as the page should draw it now."""
        if self._chat_history is None:
            return []
        naming = (
            self._chat_lists.naming_chat_ids
            if self._chat_lists is not None
            else frozenset()
        )
        activity = (
            self._chat_lists.activity_by_chat if self._chat_lists is not None else {}
        )
        return to_group_views(self._chat_history.list_chat_groups(), naming, activity)

    async def flush_interrupted(self) -> None:
        """On app shutdown, save each in-flight turn's completed tool rounds (a tool-call entry with all its tool rows) as interrupted."""
        if self._chat_history is None:
            return
        for chat in list(self._chats.values()):
            in_flight = chat.state.get(IN_FLIGHT_KEY)
            if not (
                chat.is_replying()
                and chat.is_saved
                and isinstance(in_flight, InFlightTurn)
            ):
                continue
            position, entries = interrupted_turn(
                stored_entries(history_of(chat.state)), in_flight
            )
            if self._chat_history.save_turn(chat.session_id, position, entries):
                chat.state.set(FLUSHED_KEY, True)

    async def discard_chat(self, chat_id: str, acting_chat_id: str) -> None:
        """After its row was deleted: stop the chat's reply, cancel its tasks, tell the tab showing it, drop it from memory."""
        chat = self._chats.get(chat_id)
        if chat is None:
            return
        closer = self._closers.pop(chat_id, None)
        if closer is not None:
            closer.cancel()
        chat.is_saved = False  # nothing may save this chat again; no await since its row was deleted
        chat.close_when_done = False
        stopping = [
            task
            for task in (chat.turn, *chat.background_tasks, *chat.tasks)
            if task is not None and not task.done()
        ]
        for task in stopping:
            task.cancel()
        await asyncio.gather(*stopping, return_exceptions=True)
        chat.reset_kaggle_socket()
        if chat.chat_lists is not None:
            chat.chat_lists.finish_naming(chat_id)
            chat.chat_lists.set_activity(chat_id, "idle")
            chat.chat_lists.forget(chat_id)
        await chat.outbox.send(
            ChatDeleted(chat_id=chat_id, by_you=chat_id == acting_chat_id)
        )
        chat.outbox.release()
        log.debug("chat %s: deleted, dropped from memory", short(chat_id))
        self._drop_chat(chat_id)

    def detach(self, session_id: str) -> None:
        """The socket is gone: delete the chat unless it reconnects within the grace period."""
        chat = self._chats.get(session_id)
        log.debug(
            "chat %s: page left (replying=%s), kept %ss for a reconnect",
            short(session_id),
            chat is not None and chat.is_replying(),
            self.grace_seconds,
        )
        self._closers[session_id] = asyncio.get_running_loop().call_later(
            self.grace_seconds, self.close, session_id
        )

    def close(self, session_id: str) -> None:
        self._closers.pop(session_id, None)
        chat = self._chats.get(session_id)
        if chat is None:
            return
        if chat.is_replying():
            chat.close_when_done = True
            log.debug(
                "chat %s: grace over but still replying -> keeps running, closes when the reply ends",
                short(session_id),
            )
            return
        log.debug(
            "chat %s: grace over and idle -> dropped from memory", short(session_id)
        )
        self._drop_chat(session_id)

    def _finish_deferred_close(self, session_id: str) -> None:
        chat = self._chats.get(session_id)
        if chat is not None and chat.close_when_done:
            log.debug(
                "chat %s: reply ended while nobody watched -> dropped from memory",
                short(session_id),
            )
            self._drop_chat(session_id)

    def _drop_chat(self, session_id: str) -> None:
        self._chats.pop(session_id, None)
        self._panel_actions.close_chat(session_id)

    def is_open(self, session_id: str) -> bool:
        return session_id in self._chats


def running_reply_of(chat: OpenChat) -> RunningReply | None:
    """The reply being written in this chat, as the page that just opened it needs to draw it; None when idle."""
    if not chat.is_replying() or chat.running_message_id is None:
        return None
    log.debug(
        "chat %s: page returned mid-reply -> sending running_reply for message %s",
        short(chat.session_id),
        short(chat.running_message_id),
    )
    in_flight = chat.state.get(IN_FLIGHT_KEY)
    if not isinstance(in_flight, InFlightTurn):
        return RunningReply(
            message_id=chat.running_message_id, text=""
        )  # the reply has not started its first step yet
    return RunningReply(
        message_id=chat.running_message_id,
        text=in_flight.answer_text(),
        group=running_work(in_flight),
    )


async def announce_activity(chat: OpenChat, activity: ChatActivity) -> None:
    """Mark the chat replying / waiting / idle in the list and push the list to every open tab."""
    log.debug(
        "chat %s: list activity -> %s (page attached=%s)",
        short(chat.session_id),
        activity,
        chat.outbox.has_socket,
    )
    if chat.chat_lists is None:
        return
    chat.chat_lists.set_activity(chat.session_id, activity)
    await push_chat_groups(chat)


async def refuse(chat: OpenChat, code: EventError, message: str) -> None:
    await chat.outbox.send(ErrorEvent(code=code, message=message))
