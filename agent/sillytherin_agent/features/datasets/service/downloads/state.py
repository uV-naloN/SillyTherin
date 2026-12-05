"""Dataset rows, the job queue and the helpers every dataset topic uses."""

import asyncio
import logging
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Generic

import httpx

from sillytherin_agent import config
from sillytherin_agent.features.datasets.clients import catalogs as sources
from sillytherin_agent.features.datasets.clients import links
from sillytherin_agent.features.datasets.models import (
    DatasetsSettings,
    PoolEntry,
    ProjectDataset,
    Source,
)
from sillytherin_agent.features.datasets.repository import project_datasets as ds
from sillytherin_agent.features.datasets.repository.pool import (
    DatasetPool,
    find_pool_file,
)
from sillytherin_agent.features.datasets.repository.project_views import (
    ProjectViews,
    visible_pool_files,
)
from sillytherin_agent.features.datasets.schemas import DatasetStatus
from sillytherin_agent.features.datasets.service.created_files import CreatedDatasets
from sillytherin_agent.features.projects import service as project_service
from sillytherin_agent.shared.errors import WorkspaceError

log = logging.getLogger(__name__)

from sillytherin_agent.features.datasets.service.downloads.callbacks import (
    FreeBytes,
    Notify,
    PanelSnapshot,
    PropsFor,
    Resolve,
    ResolveLink,
    Send,
)
from sillytherin_agent.features.datasets.service.downloads.chat_notes import ChatNotes
from sillytherin_agent.features.datasets.service.downloads.constants import (
    PROGRESS_INTERVAL,
    READY_WAIT_SECONDS,
)
from sillytherin_agent.features.datasets.service.downloads.jobs import Job
from sillytherin_agent.features.datasets.service.downloads.sizes import disk_free


class DatasetState(Generic[PanelSnapshot]):
    """Dataset rows, the job queue and the helpers every dataset topic uses."""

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
    ):
        root = config.workspace_root(root)
        self.settings = settings or DatasetsSettings()
        self.root = root
        self.props = props
        self.notify = notify
        self.chat_notes = ChatNotes(send)
        self.free_bytes = free_bytes
        self.client_factory = client_factory or (
            lambda: httpx.AsyncClient(timeout=sources.API_TIMEOUT)
        )
        self.resolve = resolve
        self.resolve_link = resolve_link
        self.progress_interval = progress_interval
        self.pool = pool or DatasetPool(root)  # index, links, and the one lock for both
        self.created = created or CreatedDatasets(
            root
        )  # files the project's own code wrote
        self.views = views or ProjectViews(
            self.pool, root
        )  # what each project's kernel may read
        self.rev = 0  # datasets_rev for NotebookProps
        self.datasets: dict[
            str, list[ProjectDataset]
        ] = {}  # project_id -> datasets (cache of its database rows)
        self.jobs: list[Job] = []  # app-wide, in queue order (running ones included)
        self.job_ids = 0
        self.ready = asyncio.Event()  # set by startup_cleanup

    @property
    def lock(self) -> asyncio.Lock:
        return self.pool.lock

    def load(self, project_id: str) -> list[ProjectDataset]:
        if project_id not in self.datasets:
            self.datasets[project_id] = ds.load_project_datasets(project_id, self.root)
        return self.datasets[project_id]

    def save(self, project_id: str) -> None:
        ds.save_project_datasets(project_id, self.load(project_id), self.root)
        self.rev += 1

    def entry(self, dataset: ProjectDataset) -> PoolEntry:
        """The pool entry a project dataset points to; an empty stand-in if the index lost it."""
        entry = self.pool.get_entry(dataset.pool_entry)
        if entry is None:
            entry = PoolEntry(
                id=dataset.pool_entry,
                source="huggingface",
                source_id="",
                revision=None,
                name=dataset.id,
                url=None,
                license=None,
            )
        return entry

    def find_dataset(
        self, project_id: str, source: Source, source_id: str
    ) -> ProjectDataset | None:
        for dataset in self.load(project_id):
            entry = self.pool.get_entry(dataset.pool_entry)
            if (
                entry is not None
                and entry.source == source
                and entry.source_id == source_id
            ):
                return dataset
        return None

    def active_jobs(self) -> list[Job]:
        """Queued and running jobs, in queue order (a copy)."""
        return list(self.jobs)

    def jobs_for(self, project_id: str, dataset_id: str) -> list[Job]:
        return [
            j
            for j in self.jobs
            if project_id in j.waiters
            and j.waiters[project_id].dataset_id == dataset_id
        ]

    def jobs_on_entry(self, entry_id: str) -> list[Job]:
        return [j for j in self.jobs if j.pool_entry == entry_id]

    def queue_position(self, job: Job) -> int:
        """0 when running; otherwise 1-based place among waiting jobs, app-wide."""
        if job.running:
            return 0
        waiting = [j for j in self.jobs if not j.running]
        return waiting.index(job) + 1

    def missing(self, project_id: str, dataset: ProjectDataset) -> list[str]:
        """Files the project should see but can't: link gone, or pooled bytes gone or changed."""
        entry = self.entry(dataset)
        return [
            p
            for p in dataset.files
            if not self.pool.is_linked(project_id, dataset.id, entry, p)
        ]

    def status(self, project_id: str, dataset: ProjectDataset) -> DatasetStatus:
        jobs = self.jobs_for(project_id, dataset.id)
        if jobs:
            return "downloading" if any(j.running for j in jobs) else "queued"
        if dataset.status == "ready" and self.missing(project_id, dataset):
            return "missing"
        return dataset.status

    def size(self, dataset: ProjectDataset) -> int:
        entry = self.entry(dataset)
        return sum(
            f.size
            for f in (find_pool_file(entry, p) for p in dataset.files)
            if f is not None
        )

    def done_bytes(self, project_id: str, dataset: ProjectDataset) -> int:
        entry = self.entry(dataset)
        jobs = self.jobs_for(project_id, dataset.id)
        if any(j.waiters[project_id].switches_entry for j in jobs):
            return sum(j.done_bytes for j in jobs)
        ready = sum(
            f.size
            for f in (find_pool_file(entry, p) for p in dataset.files)
            if f is not None and f.ready
        )
        return ready + sum(j.done_bytes for j in jobs)

    def users_by_entry(self) -> dict[str, set[str]]:
        """entry id -> project ids using it, from every project's dataset rows (one read for many rows)."""
        users: dict[str, set[str]] = {}
        for project in project_service.list_projects(self.root):
            try:
                datasets = self.load(project.id)
            except WorkspaceError:
                continue  # not migrated yet: logged by _load
            for dataset in datasets:
                users.setdefault(dataset.pool_entry, set()).add(project.id)
        return users

    async def push(self, project_id: str) -> None:
        """Send fresh props to every open panel of the project; errors only logged."""
        if not (self.props and self.notify):
            return
        try:
            await self.notify(project_id, await self.props(project_id))
        except Exception:
            log.exception("Dataset panel push failed for %s", project_id)

    async def push_all(self, project_ids: Iterable[str]) -> None:
        for project_id in sorted(set(project_ids)):
            await self.push(project_id)

    async def wait_ready(self) -> None:
        try:
            await asyncio.wait_for(self.ready.wait(), READY_WAIT_SECONDS)
        except TimeoutError:
            log.warning("Dataset startup cleanup didn't finish; continuing")

    def sync_view(self, project_id: str, datasets: list[ProjectDataset]) -> Path:
        return self.views.sync(
            project_id, visible_pool_files(datasets, self.pool.entries())
        )

    def refresh_view(
        self, project_id: str, changed: ProjectDataset | None = None
    ) -> None:
        """Under the lock: the project's kernel view follows its tab at once, so no restart is needed.

        When the view can't take the changed dataset, that dataset is marked failed and left out of
        the view, so the project never reads half of it and the rest of the tab stays readable."""
        datasets = self.load(project_id)
        try:
            self.sync_view(project_id, datasets)
        except WorkspaceError as error:
            if changed is None:
                raise
            changed.status, changed.error = "failed", str(error)[:200]
            self.save(project_id)
            self.sync_view(project_id, [d for d in datasets if d is not changed])

    def remove_entry_if_unused(self, entry_id: str) -> int:
        if self.jobs_on_entry(entry_id):
            return 0
        return self.pool.remove_unused_entry(entry_id)

    def job_folder(self, job: Job) -> Path:
        return self.pool.partial_dir() / f"job-{job.id}"

    def remove_job_folder(self, job: Job) -> None:
        """A finished, failed or cancelled job leaves no partial files."""
        ds.remove_tree(self.job_folder(job))
        try:
            self.pool.partial_dir().rmdir()  # only when empty
        except OSError:
            pass

    def switch_entry(
        self,
        project_id: str,
        dataset: ProjectDataset,
        entry: PoolEntry,
        wanted: list[str],
    ) -> None:
        """update: true — move this project (only) to another pooled version, then drop the old one if unused."""
        old_entry = dataset.pool_entry
        self.pool.unlink_dataset(project_id, dataset.id)
        dataset.pool_entry, dataset.files = entry.id, sorted(wanted)
        dataset.assistant_description = (
            None  # the note described the old version's data
        )
        self.pool.link_files(project_id, dataset.id, entry, wanted)
        self.pool.save_index()  # the new version may be new to the index; the project row points to it (FK)
        self.save(project_id)
        self.refresh_view(project_id, dataset)
        self.remove_entry_if_unused(old_entry)
