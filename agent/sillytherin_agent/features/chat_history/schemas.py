"""Saved chat groups sent to the browser."""

from typing import Literal

from sillytherin_agent.shared.wire import ServerEvent

ChatActivity = Literal[
    "idle", "replying", "waiting"
]  # waiting: a question is open and needs the customer's answer


class ChatSummary(ServerEvent):
    """One saved chat entry in the sidebar list."""

    id: str
    title: str
    is_naming: bool  # true while the summary name is being written; the page shows a loading animation
    # CH-4: what the chat is doing now, in memory only; the page draws a marker for "replying" and "waiting"
    activity: ChatActivity = "idle"


class ChatGroupView(ServerEvent):
    """One workspace's saved chats, newest activity first."""

    workspace_id: str
    workspace_name: str
    chats: list[ChatSummary]


class ChatsChanged(ServerEvent):
    """Full list of workspace chat groups pushed to every open tab after a save or rename."""

    type: Literal["chats.changed"] = "chats.changed"
    chat_groups: list[ChatGroupView]
