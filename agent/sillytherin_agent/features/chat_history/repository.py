"""SQLite-backed implementation of SavedChats."""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, insert, select, update

from sillytherin_agent.db import engine as db
from sillytherin_agent.features.chat_history.models import (
    ChatGroup,
    ChatRow,
    SavedChat,
    chat_messages,
    chats,
)
from sillytherin_agent.features.chat_history.rules import group_by_workspace
from sillytherin_agent.features.projects.models import projects


class SqlSavedChats:
    """Stores chats and message history in the workspace SQLite database."""

    def __init__(self, root: Path, clock: Callable[[], str]) -> None:
        self._root = root
        self._clock = clock

    def start_chat(
        self, workspace_id: str, chat_id: str, title: str, first_entry: dict[str, Any]
    ) -> None:
        now = self._clock()
        engine = db.database_for(self._root)
        with engine.begin() as connection:
            project_pk = connection.execute(
                select(projects.c.pk).where(projects.c.slug == workspace_id)
            ).scalar_one()
            result = connection.execute(
                insert(chats).values(
                    slug=chat_id,
                    project_pk=project_pk,
                    title=title,
                    created_at=now,
                    last_active_at=now,
                )
            )
            chat_pk = result.inserted_primary_key[0]
            connection.execute(
                insert(chat_messages).values(
                    chat_pk=chat_pk, position=0, entry=dict(first_entry)
                )
            )

    def save_turn(
        self, chat_id: str, from_position: int, entries: Sequence[dict[str, Any]]
    ) -> None:
        now = self._clock()
        engine = db.database_for(self._root)
        with engine.begin() as connection:
            chat_pk = connection.execute(
                select(chats.c.pk).where(chats.c.slug == chat_id)
            ).scalar_one()
            connection.execute(
                delete(chat_messages).where(
                    chat_messages.c.chat_pk == chat_pk,
                    chat_messages.c.position >= from_position,
                )
            )
            if entries:
                connection.execute(
                    insert(chat_messages),
                    [
                        {
                            "chat_pk": chat_pk,
                            "position": from_position + offset,
                            "entry": dict(entry),
                        }
                        for offset, entry in enumerate(entries)
                    ],
                )
            connection.execute(
                update(chats).where(chats.c.pk == chat_pk).values(last_active_at=now)
            )

    def rename_chat(self, chat_id: str, title: str) -> None:
        engine = db.database_for(self._root)
        with engine.begin() as connection:
            connection.execute(
                update(chats).where(chats.c.slug == chat_id).values(title=title)
            )

    def delete_chat(self, workspace_id: str, chat_id: str) -> bool:
        """Remove the chat and its messages, only if it belongs to this workspace; True when a chat was removed."""
        engine = db.database_for(self._root)
        in_workspace = select(projects.c.pk).where(projects.c.slug == workspace_id)
        with engine.begin() as connection:
            result = connection.execute(
                delete(chats).where(
                    chats.c.slug == chat_id, chats.c.project_pk.in_(in_workspace)
                )
            )
        return result.rowcount == 1  # its messages go with it (ON DELETE CASCADE)

    def load_chat(self, workspace_id: str, chat_id: str) -> SavedChat | None:
        """The chat's entries in `position` order, only if it belongs to this workspace; never changes `last_active_at`."""
        engine = db.database_for(self._root)
        chat_stmt = (
            select(chats.c.pk, chats.c.title)
            .select_from(chats.join(projects, chats.c.project_pk == projects.c.pk))
            .where(chats.c.slug == chat_id, projects.c.slug == workspace_id)
        )
        with engine.connect() as connection:
            chat = connection.execute(chat_stmt).first()
            if chat is None:
                return None
            entries = (
                connection.execute(
                    select(chat_messages.c.entry)
                    .where(chat_messages.c.chat_pk == chat.pk)
                    .order_by(chat_messages.c.position)
                )
                .scalars()
                .all()
            )
        return SavedChat(
            chat_id=chat_id,
            workspace_id=workspace_id,
            title=chat.title,
            entries=tuple(dict(e) for e in entries),
        )

    def list_chat_groups(self) -> list[ChatGroup]:
        engine = db.database_for(self._root)
        stmt = (
            select(
                projects.c.slug.label("workspace_id"),
                projects.c.name.label("workspace_name"),
                chats.c.slug.label("chat_id"),
                chats.c.title.label("title"),
            )
            .select_from(chats.join(projects, chats.c.project_pk == projects.c.pk))
            .order_by(
                func.lower(projects.c.name),
                projects.c.slug,
                chats.c.last_active_at.desc(),
                chats.c.pk.desc(),
            )
        )
        with engine.connect() as connection:
            rows = [
                ChatRow(
                    workspace_id=row.workspace_id,
                    workspace_name=row.workspace_name,
                    chat_id=row.chat_id,
                    title=row.title,
                )
                for row in connection.execute(stmt)
            ]
        return group_by_workspace(rows)
