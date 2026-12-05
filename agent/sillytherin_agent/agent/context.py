"""The chat the running task belongs to, so a tool deep in a turn can reach it.

The server sets it for each chat turn and panel action; outside one, `this_chat()` raises
LookupError (tests and background jobs pass what they need explicitly instead).
"""

from contextvars import ContextVar
from dataclasses import dataclass

from sillytherin_agent.agent.ports import ChatState, Toaster, UserPromptPort


@dataclass(frozen=True)
class ChatContext:
    state: ChatState
    asker: UserPromptPort
    toaster: Toaster


current_chat: ContextVar[ChatContext] = ContextVar("current_chat")


def this_chat() -> ChatContext:
    return current_chat.get()
