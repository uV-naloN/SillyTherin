"""Background dataset downloads for projects.

Quick checks run inside the tool call (ref, catalog, pool, disk, Download/Skip). Data already in
the shared pool is linked at once; the rest is fetched later on one app-wide queue with
`parallel_downloads` slots. A job fills one pool entry and serves every project waiting for those
files; each waiting project keeps its own dataset id and chat. When a job ends it pushes panel
updates, messages each waiting chat if it's still open, and leaves a one-time note for that chat's
next model turn.

`DatasetService` is the one entry point. It builds a shared `DatasetState` (rows, queue, pool
helpers) and one object per topic over it: `reading`, `requests`, `kaggle`, `deletion`,
`transfers`. Topics reach each other only through the state, a `schedule` callable, or (the
Kaggle import beside plain requests) one direct reference.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Generic

import httpx

from sillytherin_agent.features.datasets.clients import catalogs as sources
from sillytherin_agent.features.datasets.clients import links
from sillytherin_agent.features.datasets.clients.kaggle import (
    KaggleDatasetDownloads,
)
from sillytherin_agent.features.datasets.models import (
    DatasetProps,
    DatasetRecordView,
    DatasetsSettings,
    DeleteResult,
    DownloadStarted,
)
from sillytherin_agent.features.datasets.repository.pool import (
    DatasetPool,
)
from sillytherin_agent.features.datasets.repository.project_views import (
    ProjectViews,
)
from sillytherin_agent.features.datasets.service.created_files import CreatedDatasets
from sillytherin_agent.features.datasets.service.downloads.callbacks import (
    Approve,
    FreeBytes,
    Notify,
    PanelSnapshot,
    PropsFor,
    Resolve,
    ResolveLink,
    Send,
)
from sillytherin_agent.features.datasets.service.downloads.constants import (
    PROGRESS_INTERVAL,
    REF_PREFIXES,
)
from sillytherin_agent.features.datasets.service.downloads.deletion import (
    DatasetDeletion,
)
from sillytherin_agent.features.datasets.service.downloads.jobs import (
    Job,
)
from sillytherin_agent.features.datasets.service.downloads.kaggle_import import (
    KaggleImports,
)
from sillytherin_agent.features.datasets.service.downloads.reading import DatasetReading
from sillytherin_agent.features.datasets.service.downloads.requests import (
    DownloadRequests,
)
from sillytherin_agent.features.datasets.service.downloads.sizes import (
    disk_free,
    human_size,
)
from sillytherin_agent.features.datasets.service.downloads.state import DatasetState
from sillytherin_agent.features.datasets.service.downloads.transfers import (
    DatasetTransfers,
)
from sillytherin_agent.features.kaggle.models import (
    ApproveKaggleImport,
    KaggleImportSelection,
)
from sillytherin_agent.features.kaggle.schemas import KaggleDownloadResult


def forwarded(name: str) -> property:
    """A service attribute that reads and writes the shared state, so a change is seen by every topic."""
    return property(
        lambda service: getattr(service.state, name),
        lambda service, value: setattr(service.state, name, value),
    )


class DatasetService(Generic[PanelSnapshot]):
    """The only place that downloads, lists or deletes datasets."""

    def __init__(
        self,
        *,
        settings: DatasetsSettings | None = None,
        root: Path | None = None,
        props: PropsFor[PanelSnapshot] | None = None,
        notify: Notify[PanelSnapshot] | None = None,
        send: Send | None = None,
        free_bytes: FreeBytes = disk_free,
        client_factory: Callable[[], httpx.AsyncClient] | None = None,
        resolve: Resolve = sources.resolve,
        resolve_link: ResolveLink = links.resolve_link,
        progress_interval: float = PROGRESS_INTERVAL,
        pool: DatasetPool | None = None,
        created: CreatedDatasets | None = None,
        views: ProjectViews | None = None,
    ) -> None:
        self.state = DatasetState(
            settings=settings,
            root=root,
            props=props,
            notify=notify,
            send=send,
            free_bytes=free_bytes,
            client_factory=client_factory,
            resolve=resolve,
            resolve_link=resolve_link,
            progress_interval=progress_interval,
            pool=pool,
            created=created,
            views=views,
        )
        self.transfers = DatasetTransfers(self.state)
        self.requests = DownloadRequests(self.state, schedule=self.transfers.schedule)
        self.deletion = DatasetDeletion(self.state, schedule=self.transfers.schedule)
        self.kaggle = KaggleImports(
            self.state, schedule=self.transfers.schedule, requests=self.requests
        )
        self.reading = DatasetReading(self.state)

    settings = forwarded("settings")
    root = forwarded("root")
    props = forwarded("props")
    notify = forwarded("notify")
    free_bytes = forwarded("free_bytes")
    client_factory = forwarded("client_factory")
    resolve = forwarded("resolve")
    resolve_link = forwarded("resolve_link")
    progress_interval = forwarded("progress_interval")
    pool = forwarded("pool")
    created = forwarded("created")
    views = forwarded("views")
    rev = forwarded("rev")
    chat_notes = forwarded("chat_notes")

    def active_jobs(self) -> list[Job]:
        return self.state.active_jobs()

    async def sync_view(self, project_id: str) -> Path:
        return await self.reading.sync_view(project_id)

    def sync_created(self, project_id: str, by: str | None = None) -> None:
        return self.reading.sync_created(project_id, by)

    def list_for_model(self, project_id: str) -> list[DatasetRecordView]:
        return self.reading.list_for_model(project_id)

    def project_refs(self, project_id: str) -> dict[str, DatasetRecordView]:
        return self.reading.project_refs(project_id)

    def needs_description(self, project_id: str) -> list[DatasetRecordView]:
        return self.reading.needs_description(project_id)

    def view_for_model(self, project_id: str, dataset_id: str) -> DatasetRecordView:
        return self.reading.view_for_model(project_id, dataset_id)

    async def save_description(
        self, project_id: str, dataset_id: str, text: str
    ) -> DatasetRecordView:
        return await self.reading.save_description(project_id, dataset_id, text)

    def describe(self, project_id: str, dataset_id: str) -> DatasetRecordView:
        return self.reading.describe(project_id, dataset_id)

    def panel_state(self, project_id: str) -> tuple[list[DatasetProps], int]:
        return self.reading.panel_state(project_id)

    def take_notes(self, session_id: str) -> str | None:
        return self.reading.take_notes(session_id)

    def drop_notes(self, session_id: str) -> None:
        return self.reading.drop_notes(session_id)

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
    ) -> DownloadStarted:
        return await self.requests.request(
            project_id,
            session_id,
            ref,
            files,
            update,
            approve=approve,
            pasted_links=pasted_links,
        )

    async def request_kaggle_import(
        self,
        selection: KaggleImportSelection,
        downloads: KaggleDatasetDownloads,
        *,
        approve: ApproveKaggleImport,
        is_selection_current: Callable[[], bool],
    ) -> KaggleDownloadResult:
        return await self.kaggle.request_kaggle_import(
            selection,
            downloads,
            approve=approve,
            is_selection_current=is_selection_current,
        )

    async def record_kaggle_preflight_failure(
        self,
        selection: KaggleImportSelection,
        reason: str,
        is_current: Callable[[], bool],
    ) -> None:
        return await self.kaggle.record_kaggle_preflight_failure(
            selection, reason, is_current
        )

    async def delete(self, project_id: str, dataset_id: str) -> DeleteResult:
        return await self.deletion.delete(project_id, dataset_id)

    async def cancel(self, project_id: str, dataset_id: str) -> None:
        return await self.deletion.cancel(project_id, dataset_id)

    async def startup_cleanup(self) -> None:
        return await self.transfers.startup_cleanup()

    def schedule(self) -> None:
        return self.transfers.schedule()

    async def wait_idle(self) -> None:
        return await self.transfers.wait_idle()

    async def close(self) -> None:
        return await self.transfers.close()


__all__ = ["REF_PREFIXES", "Approve", "DatasetService", "Send", "human_size"]
