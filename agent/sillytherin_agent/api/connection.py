"""Manage the WebSocket connection to an open chat."""

import logging

from fastapi import WebSocket, WebSocketDisconnect

from sillytherin_agent.api.browser_views import SocketChatListSink
from sillytherin_agent.api.dispatch import handle_frame
from sillytherin_agent.api.guard import is_allowed_host, is_allowed_origin
from sillytherin_agent.api.page_bridge import PageBridge
from sillytherin_agent.api.pushes import current_chat_groups
from sillytherin_agent.api.session_frames import (
    AskOpened,
    ChatClosed,
    ErrorEvent,
    SessionReady,
    Toast,
)
from sillytherin_agent.api.sessions import (
    ChatSessions,
    OpenChat,
    running_reply_of,
    short,
)
from sillytherin_agent.features.chat.rules import history_page, keep_chat_choices
from sillytherin_agent.features.chat.schemas import ChatLine
from sillytherin_agent.features.chat.service.session_init import (
    PAGE_NOTEBOOK_KEY,
    current_selection,
    feature_toggles,
    history_of,
    opening_controls,
    pickers_for,
    start_chat_values,
    switches_for,
)
from sillytherin_agent.features.chat_history.models import SavedChat
from sillytherin_agent.features.chat_history.schemas import ChatsChanged
from sillytherin_agent.features.notebook.service.page_notebook import PageNotebook
from sillytherin_agent.features.projects import service as project_service
from sillytherin_agent.features.projects.service import set_active_project
from sillytherin_agent.shared.wire import MAX_FRAME_BYTES, MAX_ID_CHARS, EventError

POLICY_VIOLATION = 1008  # WebSocket close code: not the app's own page
MESSAGE_TOO_BIG = 1009
BAD_REQUEST_CLOSE = 4400  # application close codes: the page was refused, or the chat it asked for is gone
NOT_FOUND_CLOSE = 4404
CHAT_GONE_NOTICE = "This chat no longer exists"


def apply_requested_project(chat: OpenChat, requested_project_id: str | None) -> None:
    if not requested_project_id:
        return
    known = {
        project.id
        for project in project_service.list_projects(chat.panel_actions.notebook.root)
    }
    if requested_project_id in known:
        set_active_project(chat.state, requested_project_id)


log = logging.getLogger(__name__)


async def serve_chat(
    websocket: WebSocket,
    sessions: ChatSessions,
    requested_session_id: str | None,
    port: int,
    extra_origins: frozenset[str] = frozenset(),
    *,
    requested_project_id: str | None = None,
    open_saved: bool = False,
    page_notebook: bool = False,
) -> None:
    """Accept the socket from the app's own page, open or resume the chat, and handle its events.

    With `open_saved` (a click on a saved chat) a chat that is missing or in another workspace gets a
    "This chat no longer exists" toast and a fresh chat list, and the socket closes; nothing else changes.
    """
    origin, host = websocket.headers.get("origin"), websocket.headers.get("host")
    is_own_page = is_allowed_origin(origin, port, extra_origins) and is_allowed_host(
        host, port
    )
    if not is_own_page:
        await websocket.close(code=POLICY_VIOLATION)
        return
    await websocket.accept()
    is_rebuilt = False  # a saved chat brought back from the database: its pickers and settings start fresh
    saved: SavedChat | None = None
    was_idle = False
    if open_saved:
        reopened = await reopen_saved_chat(
            websocket, sessions, requested_session_id, requested_project_id
        )
        if reopened is None:
            return
        resumed, is_rebuilt, saved = reopened
        was_idle = (
            not resumed.is_replying()
        )  # taken with the load, so `saved` is known to hold everything
    else:
        resumed = (
            sessions.resume(requested_session_id) if requested_session_id else None
        )
    if resumed is None:
        if requested_session_id:
            await websocket.send_text(ChatClosed().model_dump_json())
        chat = sessions.open_new()
        apply_requested_project(chat, requested_project_id)
    else:
        chat = resumed
        chat.close_when_done = False
        chat.reset_kaggle_socket()
    kind = (
        "new"
        if resumed is None
        else ("rebuilt from database" if is_rebuilt else "resumed in memory")
    )
    log.debug(
        "chat %s: page connected (%s, replying=%s)",
        short(chat.session_id),
        kind,
        chat.is_replying(),
    )
    chat.outbox.attach(websocket)
    if page_notebook:
        use_page_notebook(chat)
    socket_scope = chat.kaggle
    try:
        if resumed is None:
            ready = await new_chat_ready(chat)
        elif is_rebuilt:
            ready = await rebuilt_chat_ready(chat)
        else:
            ready = await resumed_chat_ready(chat)
            if saved is not None and was_idle:
                # Opened from the list and finished in memory: the saved entries carry the steps as the live view showed them
                messages, has_more_before = messages_from_saved(saved)
                ready = ready.model_copy(
                    update={"messages": messages, "has_more_before": has_more_before}
                )
        if not chat.outbox.is_attached(websocket):
            return
        # No await between taking these and starting the send, so whatever the reply writes next reaches the page after them
        ready = ready.model_copy(update={"running_reply": running_reply_of(chat)})
        cards = chat.prompts.open_cards()
        log.debug(
            "chat %s: session.ready sent (messages=%d, running_reply=%s, open_cards=%d)",
            short(chat.session_id),
            len(ready.messages),
            ready.running_reply is not None,
            len(cards),
        )
        await chat.outbox.send(ready)
        await resend_open_cards(chat, cards)
        if chat.chat_lists is not None:
            chat.chat_lists.show(chat.session_id, SocketChatListSink(chat.outbox))
        await read_events(websocket, chat)
    except WebSocketDisconnect:
        pass
    finally:
        if chat.page_bridge is not None:
            chat.page_bridge.fail_all("JupyterLab disconnected from the agent.")
        log.debug(
            "chat %s: page disconnected (replying=%s)",
            short(chat.session_id),
            chat.is_replying(),
        )
        if chat.kaggle is socket_scope:
            if chat.chat_lists is not None:
                chat.chat_lists.forget(chat.session_id)
            chat.reset_kaggle_socket()
            chat.outbox.detach(websocket)
            if sessions.is_open(chat.session_id):
                sessions.detach(chat.session_id)


def use_page_notebook(chat: OpenChat) -> None:
    """This chat's tools read and run cells in the notebook open in JupyterLab instead of the app's own notebook."""
    if chat.page_bridge is None:
        chat.page_bridge = PageBridge(chat.outbox)
    chat.state.set(PAGE_NOTEBOOK_KEY, PageNotebook(chat.page_bridge.call))


async def new_chat_ready(chat: OpenChat) -> SessionReady:
    llm = chat.panel_actions.llm_provider
    start_chat_values(chat.state, llm)
    pickers, switches = await opening_controls(
        chat.state, chat.panel_actions.kaggle_account.status(), llm
    )
    panel = await chat.panel_actions.open_chat(chat.workspace_binding)
    return SessionReady(
        chat_id=chat.session_id,
        messages=[],
        pickers=pickers,
        settings=switches,
        panel=dict(panel),
        agent_mode=chat.agent_mode,
        chat_groups=current_chat_groups(chat),
    )


async def resumed_chat_ready(chat: OpenChat) -> SessionReady:
    chosen = feature_toggles(chat.state)
    llm = chat.panel_actions.llm_provider
    switches = keep_chat_choices(
        await switches_for(chat.state, chat.panel_actions.kaggle_account.status(), llm),
        chosen,
    )
    panel = await chat.panel_actions.open_chat(chat.workspace_binding)
    messages, has_more_before = history_page(history_of(chat.state))
    return SessionReady(
        chat_id=chat.session_id,
        messages=messages,
        has_more_before=has_more_before,
        pickers=await pickers_for(current_selection(chat.state), llm),
        settings=switches,
        panel=dict(panel),
        agent_mode=chat.agent_mode,
        chat_groups=current_chat_groups(chat),
    )


async def rebuilt_chat_ready(chat: OpenChat) -> SessionReady:
    """A saved chat brought back from the database: its Settings start at their defaults, as in a new chat."""
    pickers, switches = await opening_controls(
        chat.state,
        chat.panel_actions.kaggle_account.status(),
        chat.panel_actions.llm_provider,
    )
    panel = await chat.panel_actions.open_chat(chat.workspace_binding)
    messages, has_more_before = history_page(history_of(chat.state))
    return SessionReady(
        chat_id=chat.session_id,
        messages=messages,
        has_more_before=has_more_before,
        pickers=pickers,
        settings=switches,
        panel=dict(panel),
        agent_mode=chat.agent_mode,
        chat_groups=current_chat_groups(chat),
    )


async def reopen_saved_chat(
    websocket: WebSocket,
    sessions: ChatSessions,
    chat_id: str | None,
    workspace_id: str | None,
) -> tuple[OpenChat, bool, SavedChat] | None:
    """The chat a click on a saved chat opens, and whether it had to be rebuilt from the database.

    The database decides first, so a chat of another workspace is never reached through memory.
    When the chat can't be opened the page is told on this socket, which closes; the current chat is untouched.
    """
    if not chat_id or len(chat_id) > MAX_ID_CHARS or not workspace_id:
        await websocket.send_text(
            ErrorEvent(
                code=EventError.BAD_EVENT, message="Not a valid chat."
            ).model_dump_json()
        )
        await websocket.close(code=BAD_REQUEST_CLOSE)
        return None
    saved = sessions.load_saved(workspace_id, chat_id)
    if saved is None:
        await websocket.send_text(
            Toast(kind="warning", text=CHAT_GONE_NOTICE).model_dump_json()
        )
        await websocket.send_text(
            ChatsChanged(chat_groups=sessions.chat_groups()).model_dump_json()
        )
        await websocket.close(code=NOT_FOUND_CLOSE)
        return None
    was_open = sessions.is_open(chat_id)
    return sessions.open_saved(saved), not was_open, saved


async def resend_open_cards(chat: OpenChat, cards: list[AskOpened]) -> None:
    """After session.ready, show again each question that is still waiting for this customer's answer."""
    for card in cards:
        await chat.outbox.send(card)


def messages_from_saved(saved: SavedChat) -> tuple[list[ChatLine], bool]:
    """The newest page of a saved chat's messages with work steps as saved, for a chat in memory that is not replying."""
    return history_page(list(saved.entries))


async def read_events(websocket: WebSocket, chat: OpenChat) -> None:
    # A failed send lets go of the socket, and Starlette refuses any further read on it
    while chat.outbox.is_attached(websocket):
        frame = await websocket.receive_text()
        if not chat.outbox.is_attached(websocket):
            return
        if len(frame.encode()) > MAX_FRAME_BYTES:
            await websocket.close(code=MESSAGE_TOO_BIG)
            return
        await handle_frame(chat, frame)
