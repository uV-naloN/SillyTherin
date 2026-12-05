"""Planning and accepting a download request."""

from collections.abc import Callable
from typing import Generic

import httpx

from sillytherin_agent.features.datasets.clients import catalogs as sources
from sillytherin_agent.features.datasets.clients import links
from sillytherin_agent.features.datasets.models import (
    DatasetPlan,
    DownloadRequest,
    PlannedFile,
    PoolEntry,
    PoolFile,
    ProjectDataset,
    RequestTarget,
    Waiter,
)
from sillytherin_agent.features.datasets.repository import project_datasets as ds
from sillytherin_agent.features.datasets.repository.pool import (
    find_pool_file,
    list_ready_paths,
)
from sillytherin_agent.features.datasets.schemas import DatasetStatus, DownloadStarted
from sillytherin_agent.features.datasets.service.downloads.callbacks import (
    Approve,
    PanelSnapshot,
)
from sillytherin_agent.features.datasets.service.downloads.constants import (
    LINK_LICENCE_NOTE,
    LINK_READY_NOTE,
    MB,
    NEVER_ASK_BYTES,
    READY_NOTE,
    STARTED_NOTE,
    VIEW_FILES_MAX,
)
from sillytherin_agent.features.datasets.service.downloads.jobs import (
    FetchPlan,
    Job,
    calculate_download_bytes,
    needs_download,
)
from sillytherin_agent.features.datasets.service.downloads.sizes import human_size
from sillytherin_agent.features.datasets.service.downloads.state import DatasetState
from sillytherin_agent.features.projects import service as project_service
from sillytherin_agent.shared.clock import utc_now
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError


class DownloadRequests(Generic[PanelSnapshot]):
    """Planning and accepting a download request."""

    def __init__(
        self, state: DatasetState[PanelSnapshot], schedule: Callable[[], None]
    ) -> None:
        self.state = state
        self.schedule = schedule

    @staticmethod
    def _plan_from_entry(entry: PoolEntry, paths: list[str]) -> DatasetPlan:
        files = [f for f in (find_pool_file(entry, p) for p in paths) if f is not None]
        return DatasetPlan(
            source=entry.source,
            source_id=entry.source_id,
            name=entry.name,
            revision=entry.revision,
            url=entry.url or "",
            license=entry.license,
            files=[DownloadRequests._planned_from_pool(entry, f) for f in files],
        )

    @staticmethod
    def _planned_from_pool(entry: PoolEntry, pool_file: PoolFile) -> PlannedFile:
        """A pooled file to fetch again. An unfinished link file's stored size isn't trusted:
        the website may have sent none, or the file may have changed since."""
        url = links.download_url(
            entry.source, entry.source_id, entry.revision, pool_file.path
        )
        is_unfinished_link = entry.source == links.LINK_SOURCE and not pool_file.ready
        return PlannedFile(
            pool_file.path,
            pool_file.size,
            pool_file.checksum,
            url,
            size_is_known=not is_unfinished_link,
        )

    def _started(
        self,
        project_id: str,
        dataset: ProjectDataset,
        job: Job | None,
        files: list[PlannedFile],
        from_pool: bool,
    ) -> DownloadStarted:
        status: DatasetStatus = (
            "ready" if job is None else ("downloading" if job.running else "queued")
        )
        is_update = job is not None and job.waiters[project_id].switches_entry
        return {
            "dataset_id": dataset.id,
            "status": status,
            "already_downloaded": job is None,
            "position_in_queue": 0 if job is None else self.state.queue_position(job),
            "size_bytes": sum(f.size for f in files)
            if is_update
            else self.state.size(dataset),
            "download_bytes": 0
            if job is None
            else sum(j.total for j in self.state.jobs_for(project_id, dataset.id)),
            "path": ds.kernel_path(dataset.id),
            "files": [
                {"path": ds.kernel_path(dataset.id, f.path), "size": f.size}
                for f in files[:VIEW_FILES_MAX]
            ],
            "license": self.state.entry(dataset).license,
            "url": self.state.entry(dataset).url,
            "note": self._note(self.state.entry(dataset), job),
            "from_pool": from_pool,
        }

    @staticmethod
    def _note(entry: PoolEntry, job: Job | None) -> str:
        """What the model should do with the result; a link never has a licence to repeat."""
        if entry.source != links.LINK_SOURCE:
            return READY_NOTE if job is None else STARTED_NOTE
        return (LINK_READY_NOTE if job is None else STARTED_NOTE) + LINK_LICENCE_NOTE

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
        """Link what the pool has, queue the rest; returns before any transfer ends.

        Request flow: a project keeps its version unless `update`; a
        project new to the dataset takes the pool's newest version; only
        files the pool lacks are fetched, by joining a job that already fetches
        them or queueing one. Big downloads ask first, with the
        lock released, and everything is re-checked after.
        """
        await self.state.wait_ready()
        project_service.get_project(
            project_id, self.state.root
        )  # NOT_FOUND for an unknown project
        source, source_id = links.parse_dataset_ref(ref)
        if source == links.LINK_SOURCE:
            links.require_pasted(source_id, pasted_links)
            links.refuse_file_options(files, update)
        request = DownloadRequest(
            project_id, session_id, source, source_id, files, update, pasted_links
        )
        ask_above_bytes = self.state.settings.ask_above_mb * MB
        while True:
            async with self.state.lock:
                outcome = await self._plan_request(request, ask_above_bytes)
                if not isinstance(outcome, tuple):
                    return outcome
            plan, download_bytes = outcome
            if not await approve(plan, download_bytes):
                raise WorkspaceError(
                    ErrorCode.DECLINED, "The user chose not to download this dataset."
                )
            ask_above_bytes = NEVER_ASK_BYTES

    async def _plan_request(
        self, request: DownloadRequest, ask_above_bytes: int
    ) -> DownloadStarted | tuple[DatasetPlan, int]:
        """Under the lock: a DownloadStarted, or (plan, bytes) when the user must be asked first."""
        dataset = self.state.find_dataset(
            request.project_id, request.source, request.source_id
        )
        self._refuse_update_while_downloading(request, dataset)
        target = await self._resolve_target(request, dataset)
        fetch = self._plan_fetch(dataset, target)
        if fetch.to_fetch:
            self.check_disk(calculate_download_bytes(fetch), target.plan)
            # Pasted links don't ask yet; a size prompt for them is a separate change
            asks_first = (
                request.source != links.LINK_SOURCE
                and calculate_download_bytes(fetch) > ask_above_bytes
            )
            if asks_first:
                return (target.plan, calculate_download_bytes(fetch))
        return await self._carry_out(request, dataset, fetch)

    def _refuse_update_while_downloading(
        self, request: DownloadRequest, dataset: ProjectDataset | None
    ) -> None:
        """One version change at a time: an update waits for the running download."""
        if (
            request.update
            and dataset is not None
            and self.state.jobs_for(request.project_id, dataset.id)
        ):
            raise WorkspaceError(
                ErrorCode.BUSY,
                "This dataset is downloading; update it when that's done.",
            )

    def _plan_fetch(
        self, dataset: ProjectDataset | None, target: RequestTarget
    ) -> FetchPlan:
        """What the pool already has, what running jobs already fetch, and what's left to download."""
        entry, wanted = target.entry, [f.path for f in target.plan.files]
        if not target.is_new_entry:
            self.state.pool.ensure_ready_files_intact(entry, wanted)
        ready = list_ready_paths(entry)
        jobs_here = self.state.jobs_on_entry(entry.id)
        in_jobs = {p for j in jobs_here for p in j.paths}
        return FetchPlan(
            target=target,
            wanted=wanted,
            to_fetch=[
                f
                for f in target.plan.files
                if f.path not in ready and f.path not in in_jobs
            ],
            joined=[j for j in jobs_here if j.paths & (set(wanted) - ready)],
            switches_entry=dataset is not None and dataset.pool_entry != entry.id,
        )

    async def _carry_out(
        self, request: DownloadRequest, dataset: ProjectDataset | None, fetch: FetchPlan
    ) -> DownloadStarted:
        """Write it all: pool entry, the project's dataset, links, and the jobs it waits for."""
        project_id, entry = request.project_id, fetch.target.entry
        self.store_entry(fetch)
        dataset = dataset or self.new_dataset(request, entry)
        newly_linked = self._show_ready_files(project_id, dataset, fetch, request.files)
        job = self.queue_downloads(request, dataset, fetch)
        if needs_download(fetch):
            dataset.status = dataset.status if dataset.status == "ready" else "queued"
            dataset.error = None
        self.state.pool.save_index()
        self.state.save(project_id)
        self.schedule()
        shown_job = job or (fetch.joined[-1] if fetch.joined else None)
        shown_files = list(
            job.files if job and not fetch.joined else fetch.target.plan.files
        )
        from_pool = (
            bool(newly_linked) and shown_job is None
        )  # linked from the pool, nothing fetched
        result = self._started(project_id, dataset, shown_job, shown_files, from_pool)
        await self.state.push(project_id)
        return result

    def store_entry(self, fetch: FetchPlan) -> None:
        """A new version joins the index; files about to be fetched are listed (not ready yet)."""
        entry = fetch.target.entry
        if fetch.target.is_new_entry:
            self.state.pool.add_entry(entry)
        for f in fetch.to_fetch:
            if find_pool_file(entry, f.path) is None:
                entry.files.append(PoolFile(f.path, f.size, f.checksum))

    def _show_ready_files(
        self,
        project_id: str,
        dataset: ProjectDataset,
        fetch: FetchPlan,
        files: list[str] | None,
    ) -> list[str]:
        """Link the ready pooled files now; switch versions now when nothing is left to fetch. Newly linked paths."""
        entry = fetch.target.entry
        if fetch.switches_entry and needs_download(fetch):
            return []  # the old version stays until the new one is complete
        if fetch.switches_entry:
            self.state.switch_entry(project_id, dataset, entry, fetch.wanted)
        else:
            self._merge_selection(dataset, files)
            dataset.files = sorted(set(dataset.files) | set(fetch.wanted))
        visible_before = set(fetch.wanted) - set(
            self.state.missing(project_id, dataset)
        )
        self.state.pool.link_files(project_id, dataset.id, entry, fetch.wanted)
        newly_linked = [
            p
            for p in fetch.wanted
            if p not in visible_before and p in list_ready_paths(entry)
        ]
        if not needs_download(fetch) and not self.state.missing(project_id, dataset):
            dataset.status, dataset.error = "ready", None
            if newly_linked or dataset.linked_at is None:
                dataset.linked_at = utc_now()
        self.state.refresh_view(
            project_id, dataset
        )  # after the status, so a view failure is what the card shows
        return newly_linked

    def queue_downloads(
        self, request: DownloadRequest, dataset: ProjectDataset, fetch: FetchPlan
    ) -> Job | None:
        """Join the jobs that already fetch some of these files; queue one job for the rest."""
        project_id = request.project_id
        waiter = Waiter(
            dataset.id, request.session_id, set(fetch.wanted), fetch.switches_entry
        )
        for job in fetch.joined:
            job.waiters.setdefault(project_id, waiter)
        if not fetch.to_fetch:
            return None
        self.state.job_ids += 1
        is_link = fetch.target.entry.source == links.LINK_SOURCE
        job = Job(
            self.state.job_ids,
            fetch.target.entry.id,
            fetch.to_fetch,
            {project_id: waiter},
            is_link=is_link,
        )
        self.state.jobs.append(job)
        return job

    async def _resolve_target(
        self, request: DownloadRequest, dataset: ProjectDataset | None
    ) -> RequestTarget:
        """Which pool version and files this request is about."""
        files = request.files
        if (
            dataset is not None
            and not request.update
            and self._selection_covers(dataset.selection, files)
        ):
            return self._target_from_own_entry(dataset, files)
        pinned = self._pinned_entry(request, dataset)
        if pinned is not None and dataset is None and self._pool_covers(pinned, files):
            wanted = [
                f.path for f in pinned.files if sources.match_files([f.path], files)
            ]
            if wanted:
                return RequestTarget(
                    pinned, self._plan_from_entry(pinned, wanted), is_new_entry=False
                )
        async with self.state.client_factory() as client:
            plan = await self._fetch_plan(request, dataset, pinned, client)
        return self.target_for_plan(request, plan)

    async def _fetch_plan(
        self,
        request: DownloadRequest,
        dataset: ProjectDataset | None,
        pinned: PoolEntry | None,
        client: httpx.AsyncClient,
    ) -> DatasetPlan:
        """Ask the source what to download: the catalog's file list, or a probe of the pasted link."""
        if request.source == links.LINK_SOURCE:
            return await self.state.resolve_link(request.source_id, client=client)
        return await self.state.resolve(
            request.source,
            request.source_id,
            self._patterns(request, dataset),
            max_files=self.state.settings.max_files,
            revision=pinned.revision if pinned is not None else None,
            client=client,
        )

    def _target_from_own_entry(
        self, dataset: ProjectDataset, files: list[str] | None
    ) -> RequestTarget:
        """The project's own version covers the request: no catalog call."""
        entry = self.state.entry(dataset)
        wanted = [
            p for p in dataset.files if files is None or sources.match_files([p], files)
        ]
        if not wanted:
            raise WorkspaceError(
                ErrorCode.NO_FILES,
                "No files match that selection.",
                {"available_files": dataset.files[:100]},
            )
        return RequestTarget(
            entry, self._plan_from_entry(entry, wanted), is_new_entry=False
        )

    def _pinned_entry(
        self, request: DownloadRequest, dataset: ProjectDataset | None
    ) -> PoolEntry | None:
        """The version to stay on: the project's own, else the pool's newest; none with update."""
        if request.update:
            return None
        if dataset is not None:
            return self.state.entry(dataset)
        if request.source == links.LINK_SOURCE:
            return None  # each project downloads its own copy of a link: the file may have changed since
        entries = self.state.pool.find_entries(request.source, request.source_id)
        return entries[0] if entries else None

    @staticmethod
    def _patterns(
        request: DownloadRequest, dataset: ProjectDataset | None
    ) -> list[str] | None:
        """update: true keeps every pattern the project asked for so far, plus the new ones."""
        if dataset is None or not request.update:
            return request.files
        if dataset.selection is None:
            return None
        if request.files is None:
            return dataset.selection
        return sorted(set(dataset.selection) | set(request.files))

    def target_for_plan(
        self, request: DownloadRequest, plan: DatasetPlan
    ) -> RequestTarget:
        existing = next(
            (
                e
                for e in self.state.pool.find_entries(request.source, request.source_id)
                if e.revision == plan.revision
            ),
            None,
        )
        if existing is not None:
            return RequestTarget(existing, plan, is_new_entry=False)
        entry_id = (
            self.state.pool.make_kaggle_entry_id(request.source_id, plan.revision)
            if request.source == "kaggle"
            else self.state.pool.make_entry_id(
                ds.base_id(request.source, request.source_id), plan.revision
            )
        )
        entry = PoolEntry(
            id=entry_id,
            source=request.source,
            source_id=request.source_id,
            revision=plan.revision,
            name=plan.name,
            url=plan.url,
            license=plan.license,
            created_at=utc_now(),
            description=plan.description,
        )
        return RequestTarget(entry, plan, is_new_entry=True)

    @staticmethod
    def _selection_covers(selection: list[str] | None, files: list[str] | None) -> bool:
        return selection is None or (files is not None and set(files) <= set(selection))

    def _pool_covers(self, entry: PoolEntry, files: list[str] | None) -> bool:
        """Some project asked for at least these patterns of this entry, so its file list is complete for them."""
        users = self.state.users_by_entry().get(entry.id, set())
        selections = [
            d.selection
            for project_id in users
            for d in self.state.load(project_id)
            if d.pool_entry == entry.id
        ]
        return any(self._selection_covers(s, files) for s in selections)

    def new_dataset(self, request: DownloadRequest, entry: PoolEntry) -> ProjectDataset:
        datasets = self.state.load(request.project_id)
        dataset = ProjectDataset(
            id=ds.make_id(request.source, request.source_id, {d.id for d in datasets}),
            pool_entry=entry.id,
            selection=sorted(set(request.files)) if request.files is not None else None,
            status="queued",
            requested_at=utc_now(),
        )
        datasets.append(dataset)
        return dataset

    @staticmethod
    def _merge_selection(dataset: ProjectDataset, files: list[str] | None) -> None:
        if dataset.selection is None or files is None:
            dataset.selection = None
        else:
            dataset.selection = sorted(set(dataset.selection) | set(files))

    def check_disk(self, need: int, plan: DatasetPlan) -> None:
        """NO_SPACE when need + space reserved by queued/running jobs + margin is over the free space."""
        free = self.state.free_bytes(self.state.root)
        reserved = sum(j.remaining for j in self.state.jobs)
        margin = self.state.settings.min_free_disk_mb * MB
        if need + reserved + margin > free:
            raise WorkspaceError(
                ErrorCode.NO_SPACE,
                f"Not enough disk: this download needs {human_size(need)}, "
                f"{human_size(max(free - reserved - margin, 0))} is available.",
                {
                    "needed_bytes": need,
                    "free_bytes": free,
                    "reserved_bytes": reserved,
                    "min_free_bytes": margin,
                    "available_files": [
                        {"path": f.path, "size": f.size} for f in plan.files[:100]
                    ],
                },
            )
