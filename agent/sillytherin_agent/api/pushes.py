"""Keep the open chats reachable for background messages and Settings updates."""

from __future__ import annotations

import asyncio
import contextvars
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from sillytherin_agent.agent.ports import ChatPoster, ChatState, SettingsView, Toaster
from sillytherin_agent.features.chat.rules import keep_chat_choices
from sillytherin_agent.features.chat.service.session_init import (
    SETTINGS_KEY,
    current_selection,
    feature_toggles,
)
from sillytherin_agent.features.chat_history.models import ChatGroup
from sillytherin_agent.features.chat_history.schemas import (
    ChatActivity,
    ChatGroupView,
    ChatSummary,
)
from sillytherin_agent.features.kaggle.models import KaggleAccountStatus
from sillytherin_agent.features.kaggle.service import KAGGLE_SWITCH_ID, SignInPopup
from sillytherin_agent.features.llm_provider.models import ModelSelection
from sillytherin_agent.features.notebook.schemas import NotebookProps
from sillytherin_agent.shared.ui import Picker, SettingSwitch

if TYPE_CHECKING:
    from sillytherin_agent.api.sessions import OpenChat

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SessionWorkspaceLink:
    """One open chat as the app's services reach it: its values and its side of the screen."""

    state: ChatState
    poster: ChatPoster
    settings: SettingsView
    toaster: Toaster
    panel: PanelSink
    popup: SignInPopup


SettingsBuilder = Callable[
    [ChatState, KaggleAccountStatus], Awaitable[list[SettingSwitch]]
]
PickersBuilder = Callable[[ModelSelection], Awaitable[list[Picker]]]


class ChatRegistry:
    """Open chats by id, so a background job can message the chat that started it."""

    def __init__(
        self,
        build_settings: SettingsBuilder,
        build_pickers: PickersBuilder | None = None,
    ) -> None:
        self._build_settings = build_settings
        self._build_pickers = build_pickers
        self._links: dict[str, SessionWorkspaceLink] = {}

    def register(self, link: SessionWorkspaceLink) -> None:
        self._links[link.state.session_id] = link

    def unregister(self, session_id: str) -> None:
        self._links.pop(session_id, None)

    async def refresh_settings(self, status: KaggleAccountStatus) -> None:
        """Re-send Settings to every open chat, keeping each chat's own choices. A closed chat is skipped."""
        links = list(self._links.values())
        results = await asyncio.gather(
            *(self.resend_settings(link, status) for link in links),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, Exception):
                log.warning("Couldn't refresh Settings in a chat", exc_info=result)

    async def refresh_pickers(self) -> None:
        """Re-send the Model list to every open chat, keeping each chat's own pick; a closed chat is skipped."""
        if self._build_pickers is None:
            return
        links = list(self._links.values())
        results = await asyncio.gather(
            *(self.resend_pickers(link) for link in links), return_exceptions=True
        )
        for result in results:
            if isinstance(result, Exception):
                log.warning(
                    "Couldn't refresh the Model list in a chat", exc_info=result
                )

    async def resend_pickers(self, link: SessionWorkspaceLink) -> None:
        """Re-send one chat's pickers at its own picks."""
        assert self._build_pickers is not None
        await link.settings.show_pickers(
            await self._build_pickers(current_selection(link.state))
        )

    async def send(self, session_id: str, text: str) -> bool:
        """Post a message into that chat; False when it's closed. Errors are swallowed."""
        link = self._links.get(session_id)
        if link is None:
            return False
        try:
            await link.poster.post(text)
            return True
        except Exception:
            log.warning("Couldn't message chat %s", session_id, exc_info=True)
            return False

    async def resend_settings(
        self, link: SessionWorkspaceLink, status: KaggleAccountStatus
    ) -> None:
        """Re-send one chat's Settings and remember the Kaggle switch's new position."""
        chosen = feature_toggles(link.state)
        sent = await link.settings.show_settings(
            keep_chat_choices(await self._build_settings(link.state, status), chosen)
        )
        link.state.set(
            SETTINGS_KEY, {**chosen, KAGGLE_SWITCH_ID: sent.get(KAGGLE_SWITCH_ID)}
        )


class ChatListSink(Protocol):
    """Pushes the updated workspace chat groups to one open tab."""

    async def send_chat_groups(self, groups: list[ChatGroupView]) -> None: ...


def to_group_views(
    groups: list[ChatGroup],
    naming_chat_ids: frozenset[str] = frozenset(),
    activity_by_chat: Mapping[str, ChatActivity] | None = None,
) -> list[ChatGroupView]:
    """Convert domain ChatGroup objects into transport DTOs, marking the chats whose name is still being written.

    A chat that is replying or waiting for the customer carries that in `activity`; every other chat is "idle".
    """
    activity = activity_by_chat or {}
    return [
        ChatGroupView(
            workspace_id=group.workspace_id,
            workspace_name=group.workspace_name,
            chats=[
                ChatSummary(
                    id=chat.id,
                    title=chat.title,
                    is_naming=chat.id in naming_chat_ids,
                    activity=activity.get(chat.id, "idle"),
                )
                for chat in group.chats
            ],
        )
        for group in groups
    ]


class ChatListRegistry:
    """Open tabs by chat id, so any save or rename reaches every open tab."""

    def __init__(self) -> None:
        self._sinks: dict[str, ChatListSink] = {}
        self._naming: set[str] = set()
        self._activity: dict[str, ChatActivity] = {}

    @property
    def naming_chat_ids(self) -> frozenset[str]:
        return frozenset(self._naming)

    @property
    def activity_by_chat(self) -> Mapping[str, ChatActivity]:
        """The chats that are replying or waiting for the customer, by id; every other chat is idle."""
        return dict(self._activity)

    def set_activity(self, chat_id: str, activity: ChatActivity) -> None:
        """Remember what the chat is doing; "idle" forgets it. The caller pushes the list to the open tabs."""
        if activity == "idle":
            self._activity.pop(chat_id, None)
        else:
            self._activity[chat_id] = activity

    def start_naming(self, chat_id: str) -> None:
        self._naming.add(chat_id)

    def finish_naming(self, chat_id: str) -> None:
        self._naming.discard(chat_id)

    def show(self, chat_id: str, sink: ChatListSink) -> None:
        self._sinks[chat_id] = sink

    def forget(self, chat_id: str) -> None:
        self._sinks.pop(chat_id, None)

    async def push(self, groups: list[ChatGroup]) -> None:
        views = to_group_views(groups, self.naming_chat_ids, self.activity_by_chat)
        for chat_id, sink in list(self._sinks.items()):
            try:
                await sink.send_chat_groups(views)
            except (OSError, RuntimeError):
                self._sinks.pop(chat_id, None)


# Set during an edit action: the acting chat gets the result as the action's
# reply, so it isn't pushed there too (a push while typing would cost the cursor).
skip_session: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "skip_session", default=None
)


class PanelSink(Protocol):
    """One chat's Notebook panel."""

    async def show_panel(self, props: NotebookProps) -> None: ...


class PanelRegistry:
    """Which chats show which project's panel, so changes reach all of them."""

    def __init__(self) -> None:
        self._panels: dict[
            str, dict[str, PanelSink]
        ] = {}  # project_id -> {session_id: sink}

    def open(self, project_id: str, session_id: str, sink: PanelSink) -> None:
        """Show this chat's panel on `project_id` from now on (a chat shows one project at a time)."""
        self.unregister(session_id)
        self._panels.setdefault(project_id, {})[session_id] = sink

    def unregister(self, session_id: str) -> None:
        """Forget a closed chat's panel."""
        for panels in self._panels.values():
            panels.pop(session_id, None)

    async def push(self, project_id: str, props: NotebookProps) -> None:
        """Send new props to every open panel of the project; a closed tab is skipped."""
        skip = skip_session.get()
        sinks = [
            sink
            for session_id, sink in self._panels.get(project_id, {}).items()
            if session_id != skip
        ]
        await asyncio.gather(
            *(sink.show_panel(props) for sink in sinks), return_exceptions=True
        )


def current_chat_groups(chat: OpenChat) -> list[ChatGroupView]:
    if chat.chat_history is None:
        return []
    naming_chat_ids = (
        chat.chat_lists.naming_chat_ids if chat.chat_lists is not None else frozenset()
    )
    activity = chat.chat_lists.activity_by_chat if chat.chat_lists is not None else {}
    return to_group_views(
        chat.chat_history.list_chat_groups(), naming_chat_ids, activity
    )


async def push_chat_groups(chat: OpenChat) -> None:
    if chat.chat_history is None or chat.chat_lists is None:
        return
    await chat.chat_lists.push(chat.chat_history.list_chat_groups())
