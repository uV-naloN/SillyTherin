"""Deleting a dataset and stopping its downloads."""

import contextlib
from collections.abc import Callable
from typing import Generic

from sillytherin_agent.features.datasets.models import (
    DeleteResult,
)
from sillytherin_agent.features.datasets.repository import project_datasets as ds
from sillytherin_agent.features.datasets.repository.pool import (
    list_ready_paths,
)
from sillytherin_agent.features.datasets.service.downloads.callbacks import (
    PanelSnapshot,
)
from sillytherin_agent.features.datasets.service.downloads.jobs import Job
from sillytherin_agent.features.datasets.service.downloads.state import DatasetState
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError


class DatasetDeletion(Generic[PanelSnapshot]):
    """Deleting a dataset and stopping its downloads."""

    def __init__(
        self, state: DatasetState[PanelSnapshot], schedule: Callable[[], None]
    ) -> None:
        self.state = state
        self.schedule = schedule

    async def delete(self, project_id: str, dataset_id: str) -> DeleteResult:
        """Remove the dataset from this project; its pool entry goes when no project uses it."""
        if self.state.created.owns(project_id, dataset_id):
            return await self._delete_created(project_id, dataset_id)
        async with self.state.lock:
            datasets = self.state.load(project_id)
            dataset = (
                ds.find_project_dataset(datasets, dataset_id)
                if isinstance(dataset_id, str)
                else None
            )
            if dataset is None:
                raise WorkspaceError(ErrorCode.NOT_FOUND, "Unknown dataset.")
            if self.state.jobs_for(project_id, dataset_id):
                raise WorkspaceError(
                    ErrorCode.BUSY, "This dataset is downloading. Cancel it first."
                )
            self.state.pool.unlink_dataset(project_id, dataset.id)
            datasets.remove(dataset)
            self.state.save(project_id)
            self.state.refresh_view(project_id)
            freed = self.state.remove_entry_if_unused(dataset.pool_entry)
            still_used_by = len(self.state.pool.projects_using(dataset.pool_entry))
        await self.state.push(project_id)
        return {
            "deleted": dataset_id,
            "freed_bytes": freed,
            "still_used_by": still_used_by,
        }

    async def _delete_created(self, project_id: str, dataset_id: str) -> DeleteResult:
        """A created file has no pool entry and no other user: its bytes are freed here."""
        freed = await self.state.created.delete(project_id, dataset_id)
        self.state.rev += 1
        await self.state.push(project_id)
        return {"deleted": dataset_id, "freed_bytes": freed, "still_used_by": 0}

    async def cancel(self, project_id: str, dataset_id: str) -> None:
        """Stop waiting for a download in this project only; the job stops when no project waits."""
        jobs = (
            self.state.jobs_for(project_id, dataset_id)
            if isinstance(dataset_id, str)
            else []
        )
        if not jobs:
            raise WorkspaceError(ErrorCode.NOT_FOUND, "No download to cancel.")
        entry_ids = {j.pool_entry for j in jobs}
        for job in jobs:
            del job.waiters[project_id]
            if not job.waiters:
                await self._stop_job(job)
        async with self.state.lock:
            self._drop_unfinished(project_id, dataset_id)
            for entry_id in entry_ids:
                self.state.remove_entry_if_unused(entry_id)
        self.schedule()
        await self.state.push(project_id)

    async def _stop_job(self, job: Job) -> None:
        job.cancelled = True
        if job.task is not None:
            job.task.cancel()
            with contextlib.suppress(BaseException):
                await job.task
        # A task cancelled before it started never runs its own cleanup
        if job in self.state.jobs:
            self.state.jobs.remove(job)
        self.state.remove_job_folder(job)

    def _drop_unfinished(self, project_id: str, dataset_id: str) -> None:
        """After a cancel: keep what the project can already use (its current version); no files → no dataset."""
        datasets = self.state.load(project_id)
        dataset = ds.find_project_dataset(datasets, dataset_id)
        if dataset is None:
            return
        if self.state.entry(dataset).source == "kaggle":
            self.state.pool.unlink_dataset(project_id, dataset_id)
            datasets.remove(dataset)
            self.state.save(project_id)
            self.state.refresh_view(project_id)
            return
        ready = list_ready_paths(self.state.entry(dataset))
        dataset.files = [p for p in dataset.files if p in ready]
        if dataset.files and not self.state.jobs_for(project_id, dataset_id):
            dataset.status = "ready"
        elif not dataset.files:
            self.state.pool.unlink_dataset(project_id, dataset_id)
            datasets.remove(dataset)
        self.state.save(project_id)
        self.state.refresh_view(project_id)
