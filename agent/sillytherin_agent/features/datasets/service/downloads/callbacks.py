"""The callables the dataset service receives at startup."""

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TypeVar

from sillytherin_agent.features.datasets.models import (
    DatasetPlan,
)

Send = Callable[
    [str, str], Awaitable[bool]
]  # (session_id, text) -> sent? (False when the chat is closed)


Approve = Callable[
    [DatasetPlan, int], Awaitable[bool]
]  # (plan, download_bytes) -> Download?


PanelSnapshot = TypeVar("PanelSnapshot")


Notify = Callable[[str, PanelSnapshot], Awaitable[None]]


PropsFor = Callable[[str], Awaitable[PanelSnapshot]]


FreeBytes = Callable[[Path], int]


Resolve = Callable[..., Awaitable[DatasetPlan]]


ResolveLink = Callable[
    ..., Awaitable[DatasetPlan]
]  # (link, *, client) -> one-file plan
