"""Importing a Kaggle dataset the user picked."""

from collections.abc import Callable
from typing import Generic

from sillytherin_agent.features.datasets.clients.kaggle import (
    KaggleDatasetDownloads,
)
from sillytherin_agent.features.datasets.models import (
    DatasetPlan,
    DownloadRequest,
    PlannedFile,
    PoolEntry,
    ProjectDataset,
    RequestTarget,
)
from sillytherin_agent.features.datasets.repository.pool import (
    find_pool_file,
)
from sillytherin_agent.features.datasets.service.downloads.callbacks import (
    PanelSnapshot,
)
from sillytherin_agent.features.datasets.service.downloads.constants import MB
from sillytherin_agent.features.datasets.service.downloads.jobs import (
    FetchPlan,
    KaggleTransfer,
    calculate_download_bytes,
    needs_download,
)
from sillytherin_agent.features.datasets.service.downloads.requests import (
    DownloadRequests,
)
from sillytherin_agent.features.datasets.service.downloads.state import DatasetState
from sillytherin_agent.features.kaggle.models import (
    ApproveKaggleImport,
    KaggleApprovalOffer,
    KaggleImportError,
    KaggleImportSelection,
)
from sillytherin_agent.features.kaggle.schemas import KaggleDownloadResult
from sillytherin_agent.features.projects import service as project_service
from sillytherin_agent.shared.clock import utc_now
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError


class KaggleImports(Generic[PanelSnapshot]):
    """Importing a Kaggle dataset the user picked."""

    def __init__(
        self,
        state: DatasetState[PanelSnapshot],
        schedule: Callable[[], None],
        requests: DownloadRequests[PanelSnapshot],
    ) -> None:
        self.state = state
        self.schedule = schedule
        self.requests = requests

    async def request_kaggle_import(
        self,
        selection: KaggleImportSelection,
        downloads: KaggleDatasetDownloads,
        *,
        approve: ApproveKaggleImport,
        is_selection_current: Callable[[], bool],
    ) -> KaggleDownloadResult:
        await self.state.wait_ready()
        async with self.state.lock:
            self._require_kaggle_selection(selection, downloads, is_selection_current)
            active = self._existing_kaggle_import(selection)
            if active is not None:
                return {"state": "accepted", "dataset_id": active.id}
        plan = await self._resolve_kaggle(selection, downloads, is_selection_current)
        offered = await self._accept_or_offer_kaggle(
            selection, plan, downloads, is_selection_current
        )
        if not isinstance(offered, KaggleApprovalOffer):
            return offered
        if not await approve(offered):
            return {"state": "skipped"}
        if not is_selection_current():
            raise WorkspaceError(
                KaggleImportError.STALE_APPROVAL,
                "The project or Kaggle account changed. Try again.",
            )
        plan = await self._resolve_kaggle(selection, downloads, is_selection_current)
        result = await self._accept_or_offer_kaggle(
            selection, plan, downloads, is_selection_current, approved=offered
        )
        assert not isinstance(result, KaggleApprovalOffer)
        return result

    def _require_kaggle_selection(
        self,
        selection: KaggleImportSelection,
        downloads: KaggleDatasetDownloads,
        is_current: Callable[[], bool],
    ) -> None:
        downloads.require_generation(selection.account_generation)
        if not is_current():
            raise WorkspaceError(
                KaggleImportError.STALE_PROJECT,
                "The project or picker changed. Open /kaggle and try again.",
            )
        project_service.get_project(selection.project_id, self.state.root)

    def _existing_kaggle_import(
        self, selection: KaggleImportSelection
    ) -> ProjectDataset | None:
        dataset = self.state.find_dataset(selection.project_id, "kaggle", selection.ref)
        if dataset is not None and self.state.status(selection.project_id, dataset) in (
            "ready",
            "queued",
            "downloading",
        ):
            return dataset
        return None

    async def _resolve_kaggle(
        self,
        selection: KaggleImportSelection,
        downloads: KaggleDatasetDownloads,
        is_current: Callable[[], bool],
    ) -> DatasetPlan:
        try:
            return await downloads.resolve_current(
                selection, max_files=self.state.settings.max_files
            )
        except WorkspaceError as error:
            if error.code == ErrorCode.DOWNLOAD_FAILED and is_current():
                await self.record_kaggle_preflight_failure(
                    selection, error.message, is_current
                )
            raise

    async def record_kaggle_preflight_failure(
        self,
        selection: KaggleImportSelection,
        reason: str,
        is_current: Callable[[], bool],
    ) -> None:
        project_id = selection.project_id
        async with self.state.lock:
            if not is_current() or self._existing_kaggle_import(selection) is not None:
                return
            dataset = self.state.find_dataset(project_id, "kaggle", selection.ref)
            if dataset is None:
                request = DownloadRequest(
                    project_id, "", "kaggle", selection.ref, None, False
                )
                plan = DatasetPlan(
                    "kaggle", selection.ref, selection.ref, None, "", None, []
                )
                target = self.requests.target_for_plan(request, plan)
                if target.is_new_entry:
                    self.state.pool.add_entry(target.entry)
                    self.state.pool.save_index()
                dataset = self.requests.new_dataset(request, target.entry)
            dataset.status, dataset.error = "failed", reason[:200]
            self.state.refresh_view(project_id, dataset)
            self.state.save(project_id)
        await self.state.push(project_id)

    async def _accept_or_offer_kaggle(
        self,
        selection: KaggleImportSelection,
        plan: DatasetPlan,
        downloads: KaggleDatasetDownloads,
        is_current: Callable[[], bool],
        *,
        approved: KaggleApprovalOffer | None = None,
    ) -> KaggleDownloadResult | KaggleApprovalOffer:
        project_id = selection.project_id
        if not plan.files:
            raise WorkspaceError(
                ErrorCode.NO_FILES, "Kaggle dataset has no downloadable files."
            )
        async with self.state.lock:
            if approved and (not is_current() or approved.revision != plan.revision):
                raise WorkspaceError(
                    KaggleImportError.STALE_APPROVAL,
                    "This Kaggle download changed. Try again.",
                )
            self._require_kaggle_selection(selection, downloads, is_current)
            active = self._existing_kaggle_import(selection)
            if active is not None:
                return {"state": "accepted", "dataset_id": active.id}
            request = DownloadRequest(
                project_id, "", "kaggle", selection.ref, None, False
            )
            target = self.requests.target_for_plan(request, plan)
            pending_bytes, fetch = self._plan_kaggle_fetch(
                target, selection.account_generation
            )
            if fetch.to_fetch:
                self.requests.check_disk(calculate_download_bytes(fetch), plan)
            if approved and pending_bytes > approved.download_bytes:
                raise WorkspaceError(
                    KaggleImportError.STALE_APPROVAL,
                    "This download needs more space than approved. Try again.",
                )
            if (
                approved is None
                and pending_bytes > self.state.settings.ask_above_mb * MB
            ):
                return KaggleApprovalOffer(
                    selection, plan.name, plan.revision or "", pending_bytes
                )
            transfer = KaggleTransfer(downloads, selection, plan.revision or "")
            dataset = self._stage_kaggle_fetch(request, fetch, transfer)
        await self.state.push(project_id)
        return {"state": "accepted", "dataset_id": dataset.id}

    def _plan_kaggle_fetch(
        self, target: RequestTarget, generation: int
    ) -> tuple[int, FetchPlan]:
        entry = target.entry
        jobs = [] if target.is_new_entry else self.state.jobs_on_entry(entry.id)
        if any(
            job.kaggle is None or job.kaggle.selection.account_generation != generation
            for job in jobs
        ):
            raise WorkspaceError(
                ErrorCode.BUSY,
                "An earlier Kaggle download is still stopping. Try again.",
            )
        wanted = [file.path for file in target.plan.files]
        missing = [
            file
            for file in target.plan.files
            if not self._is_verified_kaggle_file(entry, file)
        ]
        running_paths = set().union(*(job.paths for job in jobs))
        to_fetch = [file for file in missing if file.path not in running_paths]
        return sum(file.size for file in missing), FetchPlan(
            target, wanted, to_fetch, jobs, False
        )

    def _is_verified_kaggle_file(self, entry: PoolEntry, file: PlannedFile) -> bool:
        stored = find_pool_file(entry, file.path)
        return (
            stored is not None
            and stored.ready
            and stored.size == file.size
            and self.state.pool.is_file_unchanged(entry, stored)
        )

    def _stage_kaggle_fetch(
        self, request: DownloadRequest, fetch: FetchPlan, transfer: KaggleTransfer
    ) -> ProjectDataset:
        project_id, entry = request.project_id, fetch.target.entry
        self.requests.store_entry(fetch)
        dataset = self.state.find_dataset(
            project_id, "kaggle", request.source_id
        ) or self.requests.new_dataset(request, entry)
        previous_entry = dataset.pool_entry
        if not needs_download(fetch):
            self.state.pool.link_files(project_id, dataset.id, entry, fetch.wanted)
        else:
            self.state.pool.unlink_dataset(project_id, dataset.id)
        if previous_entry != entry.id:
            dataset.assistant_description = None
        dataset.pool_entry, dataset.files = entry.id, sorted(fetch.wanted)
        dataset.status, dataset.error = (
            ("queued" if needs_download(fetch) else "ready"),
            None,
        )
        dataset.linked_at = None if needs_download(fetch) else utc_now()
        job = self.requests.queue_downloads(request, dataset, fetch)
        if job is not None:
            job.kaggle = transfer
        self.state.pool.save_index()
        self.state.save(project_id)
        self.state.refresh_view(project_id, dataset)
        if previous_entry != entry.id:
            self.state.remove_entry_if_unused(previous_entry)
        self.schedule()
        return dataset
