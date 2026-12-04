"""Persist conversations and coordinate title generation."""

import asyncio
import logging
from collections.abc import Sequence
from typing import Any, Protocol

from sqlalchemy.exc import SQLAlchemyError

from sillytherin_agent.features.chat_history.constants import TITLE_TIMEOUT_SECONDS
from sillytherin_agent.features.chat_history.models import ChatGroup, SavedChat
from sillytherin_agent.features.chat_history.rules import (
    clean_generated_title,
    title_from_first_message,
)

log = logging.getLogger(__name__)


class SavedChats(Protocol):
    """Durable store for chat conversations and their sidebar summaries."""

    def start_chat(
        self, workspace_id: str, chat_id: str, title: str, first_entry: dict[str, Any]
    ) -> None: ...

    def save_turn(
        self, chat_id: str, from_position: int, entries: Sequence[dict[str, Any]]
    ) -> None: ...

    def rename_chat(self, chat_id: str, title: str) -> None: ...

    def list_chat_groups(self) -> list[ChatGroup]: ...

    def load_chat(self, workspace_id: str, chat_id: str) -> SavedChat | None: ...

    def delete_chat(self, workspace_id: str, chat_id: str) -> bool: ...


class ChatDeleteFailed(Exception):
    """The chat could not be deleted because the store failed; nothing was deleted."""


class ChatTitleWriter(Protocol):
    """Generates a short one-line title from the first user message."""

    async def summarise(self, first_message: str, model: str) -> str: ...


class ChatHistoryService:
    """Save chat turns and replace fallback titles when a summary is available."""

    def __init__(
        self, saved_chats: SavedChats, title_writer: ChatTitleWriter | None = None
    ) -> None:
        self._saved_chats = saved_chats
        self._title_writer = title_writer

    @property
    def has_title_writer(self) -> bool:
        return self._title_writer is not None

    def start_chat(self, workspace_id: str, chat_id: str, text: str) -> bool:
        fallback_title = title_from_first_message(text)
        try:
            self._saved_chats.start_chat(
                workspace_id, chat_id, fallback_title, {"role": "user", "content": text}
            )
        except (SQLAlchemyError, OSError) as error:
            log.warning("Couldn't save new chat (%s)", type(error).__name__)
            return False
        return True

    def save_turn(
        self, chat_id: str, from_position: int, entries: Sequence[dict[str, Any]]
    ) -> bool:
        try:
            self._saved_chats.save_turn(chat_id, from_position, entries)
        except (SQLAlchemyError, OSError) as error:
            log.warning("Couldn't save chat turn (%s)", type(error).__name__)
            return False
        return True

    def list_chat_groups(self) -> list[ChatGroup]:
        return self._saved_chats.list_chat_groups()

    def load_chat(self, workspace_id: str, chat_id: str) -> SavedChat | None:
        """The saved chat to reopen, or None if it is missing or belongs to another workspace."""
        try:
            return self._saved_chats.load_chat(workspace_id, chat_id)
        except (SQLAlchemyError, OSError) as error:
            log.warning("Couldn't load saved chat (%s)", type(error).__name__)
            return None

    def delete_chat(self, workspace_id: str, chat_id: str) -> bool:
        """True when the chat of this workspace was deleted; False when there was none. Raises ChatDeleteFailed."""
        try:
            return self._saved_chats.delete_chat(workspace_id, chat_id)
        except (SQLAlchemyError, OSError) as error:
            log.warning("Couldn't delete saved chat (%s)", type(error).__name__)
            raise ChatDeleteFailed from error

    async def summarise_and_rename(
        self, chat_id: str, first_message: str, model: str
    ) -> None:
        if self._title_writer is None:
            return
        title = await write_clean_title(self._title_writer, first_message, model)
        if title is None:
            return
        try:
            self._saved_chats.rename_chat(chat_id, title)
        except (SQLAlchemyError, OSError) as error:
            log.warning("Couldn't rename saved chat (%s)", type(error).__name__)


async def write_clean_title(
    title_writer: ChatTitleWriter, first_message: str, model: str
) -> str | None:
    try:
        raw_title = await asyncio.wait_for(
            title_writer.summarise(first_message, model), timeout=TITLE_TIMEOUT_SECONDS
        )
    except Exception as error:  # noqa: BLE001 - title summary is best-effort for any provider error
        log.warning("Chat title summary failed (%s)", type(error).__name__)
        return None
    return clean_generated_title(raw_title)
