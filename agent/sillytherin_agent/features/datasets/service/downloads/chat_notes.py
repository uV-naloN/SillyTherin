"""Messages and next-turn notes for the chat that started a download."""

import logging

log = logging.getLogger(__name__)

from sillytherin_agent.features.datasets.service.downloads.callbacks import Send
from sillytherin_agent.features.datasets.service.downloads.constants import NOTE_HEADER


class ChatNotes:
    """Finish messages for the chat that started a download, plus notes for that chat's next model turn."""

    def __init__(self, send: Send | None):
        self.send = send
        self.pending_lines: dict[
            str, list[str]
        ] = {}  # session_id -> pending finish lines

    async def tell(self, session_id: str, message: str, note: str) -> None:
        """Message the starting chat; leave a note for its next turn only if the chat is still open."""
        was_sent = False
        if self.send:
            try:
                was_sent = await self.send(session_id, message)
            except Exception:
                log.exception("Couldn't message chat %s", session_id)
        if was_sent:
            self.pending_lines.setdefault(session_id, []).append(note)

    def take(self, session_id: str) -> str | None:
        lines = self.pending_lines.pop(session_id, None)
        if not lines:
            return None
        return "\n".join([NOTE_HEADER, *lines])

    def drop(self, session_id: str) -> None:
        self.pending_lines.pop(session_id, None)
