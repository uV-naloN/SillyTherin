"""The download queue: startup, scheduling and running a job."""

import asyncio
import contextvars
import errno
import logging
import time
from pathlib import Path
from typing import Generic

from sillytherin_agent.features.datasets.clients import links
from sillytherin_agent.features.datasets.clients.catalog_streams import stream_file
from sillytherin_agent.features.datasets.models import (
    PlannedFile,
    PoolEntry,
    PoolFile,
    Waiter,
)
from sillytherin_agent.features.datasets.repository import project_datasets as ds
from sillytherin_agent.features.datasets.repository.pool import (
    find_pool_file,
    list_ready_paths,
)
from sillytherin_agent.features.datasets.service.downloads.state import DatasetState
from sillytherin_agent.features.kaggle.models import (
    KaggleFileDownload,
)
from sillytherin_agent.features.projects import service as project_service
from sillytherin_agent.shared.clock import utc_now
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError

log = logging.getLogger(__name__)

from sillytherin_agent.features.datasets.service.downloads.callbacks import (
    PanelSnapshot,
)
from sillytherin_agent.features.datasets.service.downloads.constants import (
    MB,
    STOPPED_DURING_DOWNLOAD,
)
from sillytherin_agent.features.datasets.service.downloads.jobs import Job
from sillytherin_agent.features.datasets.service.downloads.sizes import human_size


class DatasetTransfers(Generic[PanelSnapshot]):
    """The download queue: startup, scheduling and running a job."""

    def __init__(self, state: DatasetState[PanelSnapshot]) -> None:
        self.state = state

    async def startup_cleanup(self) -> None:
        """Stale downloads -> failed; clear partial files."""
        try:
            self.state.datasets.clear()
            async with self.state.lock:
                ds.remove_tree(self.state.pool.partial_dir())
                for project in project_service.list_projects(self.state.root):
                    self._fail_stale(project.id)
                self.state.views.prune(
                    {
                        project.id
                        for project in project_service.list_projects(self.state.root)
                    }
                )
        finally:
            self.state.ready.set()

    def _fail_stale(self, project_id: str) -> None:
        try:
            datasets = self.state.load(project_id)
            stale = [d for d in datasets if d.status in ("queued", "downloading")]
            for d in stale:
                d.status, d.error = "failed", STOPPED_DURING_DOWNLOAD
            if stale:
                self.state.save(project_id)
        except Exception:
            log.exception("Dataset cleanup failed for project %s", project_id)

    def schedule(self) -> None:
        """Start waiting jobs while slots are free; one job per pool entry at a time."""
        running = [j for j in self.state.jobs if j.running]
        busy = {j.pool_entry for j in running}
        for job in self.state.jobs:
            if len(running) >= self.state.settings.parallel_downloads:
                break
            if job.running or job.pool_entry in busy:
                continue
            job.running = True
            if job.kaggle is not None:
                self.state.rev += 1
            running.append(job)
            busy.add(job.pool_entry)
            # A fresh context: the job must not carry the starting chat's context
            job.task = asyncio.get_running_loop().create_task(
                self._run_job(job), context=contextvars.Context()
            )

    async def wait_idle(self) -> None:
        """Wait until the queue is empty and no job runs (tests)."""
        while self.state.jobs:
            tasks = {
                j.task
                for j in self.state.jobs
                if j.task is not None and not j.task.done()
            }
            if not tasks:
                return  # waiting jobs with no free slot (parallel_downloads = 0)
            await asyncio.wait(tasks)

    async def close(self) -> None:
        """Cancel every job (tests and shutdown)."""
        for job in list(self.state.jobs):
            job.cancelled = True
            if job.task is not None:
                job.task.cancel()
        tasks = [j.task for j in self.state.jobs if j.task is not None]
        await asyncio.gather(*tasks, return_exceptions=True)
        self.state.jobs.clear()

    async def _on_bytes(self, job: Job, n: int) -> None:
        if job.kaggle is not None:
            job.kaggle.downloads.require_generation(
                job.kaggle.selection.account_generation
            )
        job.done_bytes += n
        free = self.state.free_bytes(self.state.root)
        if free <= self.state.settings.min_free_disk_mb * MB:
            raise WorkspaceError(ErrorCode.DOWNLOAD_FAILED, "disk full")
        now = time.monotonic()
        if now - job.last_push >= self.state.progress_interval:
            job.last_push = now
            if job.kaggle is not None:
                self.state.rev += 1
            await self.state.push_all(job.waiters)

    async def _run_job(self, job: Job) -> None:
        """Stream into .dataset-partial/job-<n>/, verify, move into the pool entry, link, push, message, note."""
        error: str | None = None
        try:
            await self.state.push_all(job.waiters)
            folder = self.state.job_folder(job)
            async with self.state.client_factory() as client:
                for f in job.files:
                    dest = ds.path_inside(folder, f.path)
                    if job.kaggle is not None:
                        await self._stream_kaggle_file(job, f, dest)
                    elif job.is_link:
                        f.size = await links.stream_link_file(
                            f,
                            dest,
                            client=client,
                            on_bytes=lambda n: self._on_bytes(job, n),
                            stall_timeout=self.state.settings.stall_timeout_seconds,
                        )
                    else:
                        await stream_file(
                            f,
                            dest,
                            client=client,
                            on_bytes=lambda n: self._on_bytes(job, n),
                            stall_timeout=self.state.settings.stall_timeout_seconds,
                        )
                    await self._commit_file(job, f, dest)
        except asyncio.CancelledError:
            if job.cancelled:
                return  # cancel() cleans up
            raise
        except WorkspaceError as e:
            error = e.message
        except OSError as e:
            if e.errno == errno.ENOSPC:
                error = "disk full"
            else:
                self._log_download_failure(job, e)
                error = "couldn't write the files (see the app log)"
        except Exception as failure:  # noqa: BLE001 - Unexpected job failures must still release the queue slot.
            self._log_download_failure(job, failure)
            error = "unexpected error (see the app log)"
        finally:
            if job in self.state.jobs:
                self.state.jobs.remove(job)
            self.state.remove_job_folder(job)
        if error is not None:
            await self._finish_failed(job, error)
        else:
            try:
                await self._finish_ready(job)
            except WorkspaceError as failure:
                await self._finish_failed(job, failure.message)
            except OSError:
                await self._finish_failed(job, "Couldn't link the downloaded files.")
        self.schedule()

    @staticmethod
    def _log_download_failure(job: Job, failure: Exception) -> None:
        if job.kaggle is not None:
            log.warning(
                "Kaggle download into %s failed (%s)",
                job.pool_entry,
                type(failure).__name__,
            )
        else:
            log.exception("Dataset download into %s failed", job.pool_entry)

    async def _stream_kaggle_file(
        self, job: Job, file: PlannedFile, destination: Path
    ) -> None:
        transfer = job.kaggle
        assert transfer is not None
        download = KaggleFileDownload(
            transfer.selection.ref,
            transfer.revision,
            file.path,
            file.size,
            transfer.selection.account_generation,
        )
        await transfer.downloads.stream_file(
            download,
            destination,
            on_bytes=lambda count: self._on_bytes(job, count),
            stall_timeout_seconds=self.state.settings.stall_timeout_seconds,
        )

    async def _commit_file(self, job: Job, f: PlannedFile, downloaded: Path) -> None:
        """Move one verified file into the pool and link it into every waiting project that sees it now."""
        async with self.state.lock:
            if job.kaggle is not None:
                job.kaggle.downloads.require_generation(
                    job.kaggle.selection.account_generation
                )
            entry = self.state.pool.get_entry(job.pool_entry)
            if entry is None:
                raise WorkspaceError(
                    ErrorCode.DOWNLOAD_FAILED,
                    "the dataset was removed during the download",
                )
            pool_file = find_pool_file(entry, f.path) or PoolFile(
                f.path, f.size, f.checksum
            )
            pool_file.size, pool_file.checksum = f.size, f.checksum
            self.state.pool.store_file(entry, pool_file, downloaded)
            self.state.pool.save_index()
            if job.kaggle is not None:
                return
            for project_id, waiter in job.waiters.items():
                dataset = ds.find_project_dataset(
                    self.state.load(project_id), waiter.dataset_id
                )
                if (
                    dataset is not None
                    and not waiter.switches_entry
                    and f.path in waiter.paths
                ):
                    self.state.pool.link_files(project_id, dataset.id, entry, [f.path])
                    self.state.refresh_view(project_id, dataset)

    async def _finish_ready(self, job: Job) -> None:
        async with self.state.lock:
            if job.kaggle is not None:
                job.kaggle.downloads.require_generation(
                    job.kaggle.selection.account_generation
                )
            entry = self.state.pool.get_entry(job.pool_entry)
            finished = [
                (project_id, w)
                for project_id, w in job.waiters.items()
                if self._finish_waiter(project_id, w, entry)
            ]
        await self.state.push_all(job.waiters)
        if job.kaggle is not None:
            return
        for project_id, waiter in finished:
            dataset = ds.find_project_dataset(
                self.state.load(project_id), waiter.dataset_id
            )
            if dataset is None:
                continue
            size, did = human_size(self.state.size(dataset)), dataset.id
            await self.state.chat_notes.tell(
                waiter.session_id,
                f"Dataset **{self.state.entry(dataset).name}** is ready ({size}) at `{ds.kernel_path(did)}/`.",
                f"- {did}: ready, {size}, files at {ds.kernel_path(did)}/",
            )

    def _finish_waiter(
        self, project_id: str, waiter: Waiter, entry: PoolEntry | None
    ) -> bool:
        """Under the lock: one project's part of a finished job. True when its dataset is now ready."""
        dataset = ds.find_project_dataset(
            self.state.load(project_id), waiter.dataset_id
        )
        if (
            dataset is None
            or entry is None
            or self.state.jobs_for(project_id, waiter.dataset_id)
        ):
            return False
        if entry.source == "kaggle":
            if not waiter.paths <= list_ready_paths(entry):
                raise WorkspaceError(
                    ErrorCode.DOWNLOAD_FAILED, "Not all Kaggle files could be verified."
                )
            self.state.pool.link_files(
                project_id, dataset.id, entry, sorted(waiter.paths)
            )
        if waiter.switches_entry:
            if not waiter.paths <= list_ready_paths(entry):
                return False
            self.state.switch_entry(project_id, dataset, entry, sorted(waiter.paths))
        dataset.status, dataset.error, dataset.linked_at = "ready", None, utc_now()
        self.state.save(project_id)
        self.state.refresh_view(
            project_id, dataset
        )  # a view failure turns the card failed, not ready
        return dataset.status == "ready"

    async def _finish_failed(self, job: Job, reason: str) -> None:
        async with self.state.lock:
            failed = []
            for project_id, waiter in job.waiters.items():
                dataset = ds.find_project_dataset(
                    self.state.load(project_id), waiter.dataset_id
                )
                if dataset is None:
                    continue
                # A failed update keeps the version the project already has; asking again shows it ready
                dataset.status = "failed"
                dataset.error = reason[:200]
                self.state.save(project_id)
                if job.kaggle is not None:
                    self.state.refresh_view(project_id)
                failed.append((waiter, self.state.entry(dataset).name))
            if job.waiters and all(w.switches_entry for w in job.waiters.values()):
                self.state.remove_entry_if_unused(job.pool_entry)
        await self.state.push_all(job.waiters)
        if job.kaggle is not None:
            return
        for waiter, name in failed:
            await self.state.chat_notes.tell(
                waiter.session_id,
                f"Download of **{name}** failed: {reason}",
                f"- {waiter.dataset_id}: failed ({reason[:200]})",
            )
