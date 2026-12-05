"""The dataset operations and per-turn facts a dataset tool needs during one chat turn."""

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Protocol

from sillytherin_agent.features.datasets.schemas import (
    DatasetRecordView,
    DeleteResult,
    DownloadStarted,
)
from sillytherin_agent.features.datasets.service.downloads import Approve

if TYPE_CHECKING:
    from sillytherin_agent.features.datasets.tools.describe import ChatLooks

ConfirmRetry = Callable[
    [str, str | None], Awaitable[bool]
]  # (name, reason) -> Download again?
ApproveDelete = Callable[
    [str, int, int], Awaitable[bool]
]  # (name, frees_bytes, shared_with) -> Delete?


class DatasetLister(Protocol):
    def list_for_model(self, project_id: str) -> list[DatasetRecordView]: ...


class UndescribedDatasets(Protocol):
    def needs_description(self, project_id: str) -> list[DatasetRecordView]: ...


class ProjectDatasetLookup(UndescribedDatasets, Protocol):
    def project_refs(self, project_id: str) -> dict[str, DatasetRecordView]: ...


class DatasetDownloader(ProjectDatasetLookup, Protocol):
    async def request(
        self,
        project_id: str,
        session_id: str,
        ref: str,
        files: list[str] | None = None,
        update: bool = False,
        *,
        approve: Approve,
        pasted_links: frozenset[str] = frozenset(),
    ) -> DownloadStarted: ...


class DatasetDescriber(Protocol):
    def view_for_model(self, project_id: str, dataset_id: str) -> DatasetRecordView: ...

    async def save_description(
        self, project_id: str, dataset_id: str, text: str
    ) -> DatasetRecordView: ...


class DatasetDeleter(Protocol):
    def describe(self, project_id: str, dataset_id: str) -> DatasetRecordView: ...

    async def delete(self, project_id: str, dataset_id: str) -> DeleteResult: ...


class DatasetAccess(
    DatasetLister, DatasetDownloader, DatasetDescriber, DatasetDeleter, Protocol
):
    """The dataset service as the tools use it."""


class DatasetToolContext(Protocol):
    """What a dataset tool reads from the running message; never shown to the model."""

    datasets: DatasetAccess
    project_id: str  # the chat's project; the model can never choose it
    session_id: str  # keys this chat's looks and downloads
    pasted_links: frozenset[
        str
    ]  # links the user really pasted; only these may be downloaded
    approve_download: Approve
    confirm_retry: ConfirmRetry
    approve_delete: ApproveDelete
    looked: "ChatLooks"  # undescribed datasets the assistant looked at in this chat


def resolve_datasets(
    context: DatasetToolContext, bound: DatasetAccess | None
) -> DatasetAccess:
    """The dataset service bound to the tool at startup, or the one the message carries."""
    return bound if bound is not None else context.datasets
