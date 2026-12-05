"""SQL tables and runtime data for saved chat history."""

from dataclasses import dataclass
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    Table,
    Text,
    UniqueConstraint,
)

from sillytherin_agent.db.base import metadata
from sillytherin_agent.features.chat_history.constants import CHAT_TITLE_MAX_CHARS


@dataclass(frozen=True)
class SavedChatSummary:
    """One saved chat row in a workspace group."""

    id: str
    title: str


@dataclass(frozen=True)
class SavedChat:
    """One saved chat read back to be reopened: its entries in order, as they were stored."""

    chat_id: str
    workspace_id: str
    title: str
    entries: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class ChatGroup:
    """Saved chats belonging to one workspace, newest activity first."""

    workspace_id: str
    workspace_name: str
    chats: tuple[SavedChatSummary, ...]


@dataclass(frozen=True)
class ChatRow:
    """Flat joined row returned by the store query before grouping."""

    workspace_id: str
    workspace_name: str
    chat_id: str
    title: str


chats = Table(
    "chats",
    metadata,
    Column("pk", Integer, primary_key=True),
    Column("slug", Text, nullable=False, unique=True),
    Column(
        "project_pk",
        Integer,
        ForeignKey("projects.pk", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("title", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    Column("last_active_at", Text, nullable=False),
    CheckConstraint(
        f"length(title) BETWEEN 1 AND {CHAT_TITLE_MAX_CHARS}", name="title_length"
    ),
    Index("ix_chats_project_pk_last_active_at", "project_pk", "last_active_at"),
)

chat_messages = Table(
    "chat_messages",
    metadata,
    Column("pk", Integer, primary_key=True),
    Column(
        "chat_pk", Integer, ForeignKey("chats.pk", ondelete="CASCADE"), nullable=False
    ),
    Column("position", Integer, nullable=False),
    Column("entry", JSON, nullable=False),
    UniqueConstraint("chat_pk", "position"),
)
