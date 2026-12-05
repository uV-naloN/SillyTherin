"""Pure rules for chat titles and saved history."""

import re
from collections.abc import Iterable, Sequence
from typing import Any

from sillytherin_agent.features.chat_history.constants import CHAT_TITLE_MAX_CHARS
from sillytherin_agent.features.chat_history.models import (
    ChatGroup,
    ChatRow,
    SavedChatSummary,
)

_MARKDOWN_EDGE_CHARS = "\"'`*_~#"
_WHITESPACE = re.compile(r"\s+")


def _single_line(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


def _truncate_title(text: str) -> str:
    if len(text) <= CHAT_TITLE_MAX_CHARS:
        return text
    cut = text[: CHAT_TITLE_MAX_CHARS - 1].rstrip()
    return f"{cut}…"


def title_from_first_message(text: str) -> str:
    """Turn the first user message into a one-line fallback title within the length limit."""
    normalized = _single_line(text)
    if not normalized:
        return "New chat"
    return _truncate_title(normalized)


def clean_generated_title(text: str) -> str | None:
    """Normalize a model-generated summary into one safe line, or None when blank."""
    line = _single_line(text)
    previous = None
    while line != previous:
        previous = line
        line = line.strip(_MARKDOWN_EDGE_CHARS).strip()
        if line.endswith("."):
            line = line[:-1].strip()
    if not line:
        return None
    return _truncate_title(line)


def group_by_workspace(rows: Iterable[ChatRow]) -> list[ChatGroup]:
    """Group pre-ordered chat rows by workspace while preserving both workspace and chat order."""
    grouped: dict[str, tuple[str, list[SavedChatSummary]]] = {}
    for row in rows:
        entry = grouped.get(row.workspace_id)
        summary = SavedChatSummary(id=row.chat_id, title=row.title)
        if entry is None:
            grouped[row.workspace_id] = (row.workspace_name, [summary])
        else:
            entry[1].append(summary)
    return [
        ChatGroup(workspace_id=workspace_id, workspace_name=name, chats=tuple(chats))
        for workspace_id, (name, chats) in grouped.items()
    ]


def stored_entries(history: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return history entries suitable for persistence, omitting the system prompt."""
    return [dict(entry) for entry in history if entry.get("role") != "system"]
