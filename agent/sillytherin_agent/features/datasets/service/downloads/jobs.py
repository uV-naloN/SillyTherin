"""The download queue's data: jobs and fetch plans."""

import asyncio
from dataclasses import dataclass, field

from sillytherin_agent.features.datasets.clients.kaggle import (
    KaggleDatasetDownloads,
)
from sillytherin_agent.features.datasets.models import (
    PlannedFile,
    RequestTarget,
    Waiter,
)
from sillytherin_agent.features.kaggle.models import (
    KaggleImportSelection,
)


@dataclass
class KaggleTransfer:
    downloads: KaggleDatasetDownloads
    selection: KaggleImportSelection
    revision: str


@dataclass
class Job:
    """One download into one pool entry, shared by every waiting project (job key = entry + files)."""

    id: int
    pool_entry: str
    files: list[PlannedFile]
    waiters: dict[str, Waiter] = field(default_factory=dict)  # project_id -> waiter
    done_bytes: int = 0
    running: bool = False
    task: asyncio.Task | None = None
    cancelled: bool = False
    last_push: float = field(default=0.0)
    is_link: bool = (
        False  # a pasted link: its size may only be known once it's downloaded
    )
    kaggle: KaggleTransfer | None = None

    @property
    def total(self) -> int:
        return sum(f.size for f in self.files)

    @property
    def remaining(self) -> int:
        return max(self.total - self.done_bytes, 0)

    @property
    def paths(self) -> set[str]:
        return {f.path for f in self.files}


@dataclass
class FetchPlan:
    """How a request is served: from the pool, by joining jobs, and by a new download."""

    target: RequestTarget
    wanted: list[str]  # every file the request is about
    to_fetch: list[PlannedFile]  # files neither pooled nor fetched by a running job
    joined: list[Job]  # jobs that already fetch some of the wanted files
    switches_entry: bool  # the project moves to another version (update: true)


def calculate_download_bytes(fetch: FetchPlan) -> int:
    return sum(f.size for f in fetch.to_fetch)


def needs_download(fetch: FetchPlan) -> bool:
    return bool(fetch.to_fetch or fetch.joined)
