"""What the model and the panel see of a project's datasets."""

from pathlib import Path
from typing import Generic

from sillytherin_agent.features.datasets.models import ProjectDataset
from sillytherin_agent.features.datasets.repository import project_datasets as ds
from sillytherin_agent.features.datasets.repository.pool import (
    find_pool_file,
)
from sillytherin_agent.features.datasets.rules import (
    describe_need,
    load_code,
    one_line_description,
)
from sillytherin_agent.features.datasets.schemas import DatasetProps, DatasetRecordView
from sillytherin_agent.features.datasets.service.downloads.callbacks import (
    PanelSnapshot,
)
from sillytherin_agent.features.datasets.service.downloads.constants import (
    PANEL_FILES_MAX,
    REF_PREFIXES,
    VIEW_FILES_MAX,
)
from sillytherin_agent.features.datasets.service.downloads.state import DatasetState
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError


class DatasetReading(Generic[PanelSnapshot]):
    """What the model and the panel see of a project's datasets."""

    def __init__(self, state: DatasetState[PanelSnapshot]) -> None:
        self.state = state

    def _view(
        self, project_id: str, dataset: ProjectDataset, users: dict[str, set[str]]
    ) -> DatasetRecordView:
        status = self.state.status(project_id, dataset)
        entry = self.state.entry(dataset)
        jobs = self.state.jobs_for(project_id, dataset.id)
        waiting = [self.state.queue_position(j) for j in jobs if not j.running]
        view: DatasetRecordView = {
            "dataset_id": dataset.id,
            "name": entry.name,
            "status": status,
            "done_bytes": self.state.done_bytes(project_id, dataset)
            if status == "downloading"
            else None,
            "position_in_queue": min(waiting)
            if status == "queued" and waiting
            else None,
            "size_bytes": self.state.size(dataset),
            "license": entry.license,
            "url": entry.url,
            "path": ds.kernel_path(dataset.id),
            "files": [
                ds.kernel_path(dataset.id, p) for p in dataset.files[:VIEW_FILES_MAX]
            ],
            "file_count": len(dataset.files),
            "missing_files": self.state.missing(project_id, dataset)
            if status == "missing"
            else [],
            "downloaded_at": dataset.linked_at,
            "error": dataset.error,
            "shared_with": len(users.get(dataset.pool_entry, set()) - {project_id}),
            "origin": "downloaded",
            "description": entry.description,
            "columns": None,
            "assistant_description": dataset.assistant_description,
        }
        view["describe"] = describe_need(view)
        view["load_code"] = load_code(view)
        return view

    async def sync_view(self, project_id: str) -> Path:
        """Rebuild the project's kernel view from its tab under the pool lock; returns the folder to mount."""
        async with self.state.lock:
            return self.state.sync_view(project_id, self.state.load(project_id))

    def sync_created(self, project_id: str, by: str | None = None) -> None:
        """NotebookService.after_run: scan the project's files/ and bump datasets_rev when created rows changed."""
        if self.state.created.sync(project_id, by):
            self.state.rev += 1

    def list_for_model(self, project_id: str) -> list[DatasetRecordView]:
        """dataset_list result: every dataset with status, progress and /work paths."""
        users = self.state.users_by_entry()
        downloaded = [
            self._view(project_id, d, users) for d in self.state.load(project_id)
        ]
        return downloaded + self.state.created.model_views(project_id)

    def project_refs(self, project_id: str) -> dict[str, DatasetRecordView]:
        """ "hf:<id>" / "zenodo:<id>" → this project's own row for that catalog entry; link and created rows left out."""
        try:
            datasets = self.state.load(project_id)
        except WorkspaceError:
            return {}  # unknown project
        users = self.state.users_by_entry()
        refs: dict[str, DatasetRecordView] = {}
        for dataset in datasets:
            entry = self.state.pool.get_entry(dataset.pool_entry)
            prefix = REF_PREFIXES.get(entry.source) if entry is not None else None
            if prefix:
                refs[f"{prefix}:{entry.source_id}"] = self._view(
                    project_id, dataset, users
                )
        return refs

    def needs_description(self, project_id: str) -> list[DatasetRecordView]:
        """Ready rows that say nothing about themselves and may be looked at freely (describe "write")."""
        return [
            v for v in self.list_for_model(project_id) if v.get("describe") == "write"
        ]

    def view_for_model(self, project_id: str, dataset_id: str) -> DatasetRecordView:
        """One of this project's datasets as dataset_list shows it (either kind); NOT_FOUND otherwise."""
        view = next(
            (
                v
                for v in self.list_for_model(project_id)
                if v["dataset_id"] == dataset_id
            ),
            None,
        )
        if view is None:
            raise WorkspaceError(ErrorCode.NOT_FOUND, "Unknown dataset.")
        return view

    async def save_description(
        self, project_id: str, dataset_id: str, text: str
    ) -> DatasetRecordView:
        """Store the assistant's one-line description on one of this project's datasets; returns the new view.

        Only a row that says nothing about itself takes one (NOT_NEEDED otherwise).
        """
        view = self.view_for_model(project_id, dataset_id)
        if view["describe"] is None:
            raise WorkspaceError(
                ErrorCode.NOT_NEEDED,
                "This dataset already says what it holds, or isn't ready.",
            )
        line = one_line_description(text) if isinstance(text, str) else ""
        if not line:
            raise WorkspaceError(
                ErrorCode.BAD_DESCRIPTION,
                "Give a one-line description of what the data holds.",
            )
        if view["origin"] == "created":
            self.state.created.save_description(project_id, dataset_id, line)
        else:
            async with self.state.lock:
                dataset = ds.find_project_dataset(
                    self.state.load(project_id), dataset_id
                )
                if dataset is None:
                    raise WorkspaceError(ErrorCode.NOT_FOUND, "Unknown dataset.")
                dataset.assistant_description = line
                self.state.save(project_id)
        self.state.rev += 1
        await self.state.push(project_id)
        return self.view_for_model(project_id, dataset_id)

    def describe(self, project_id: str, dataset_id: str) -> DatasetRecordView:
        """One dataset, for the Delete / Keep prompt (name, size it frees, other users)."""
        dataset = (
            ds.find_project_dataset(self.state.load(project_id), dataset_id)
            if isinstance(dataset_id, str)
            else None
        )
        if dataset is None:
            raise WorkspaceError(ErrorCode.NOT_FOUND, "Unknown dataset.")
        return self._view(project_id, dataset, self.state.users_by_entry())

    def panel_state(self, project_id: str) -> tuple[list[DatasetProps], int]:
        """(datasets, datasets_rev) for NotebookProps; NotebookService calls this in _props."""
        users = self.state.users_by_entry()
        rows: list[DatasetProps] = []
        try:
            datasets = self.state.load(project_id)
        except WorkspaceError:
            return rows, self.state.rev  # not migrated yet; logged by _load
        for dataset in datasets:
            view = self._view(project_id, dataset, users)
            entry = self.state.entry(dataset)
            status = view["status"]
            rows.append(
                {
                    "id": dataset.id,
                    "name": entry.name,
                    "source": entry.source,
                    **(
                        {"kaggle_ref": entry.source_id}
                        if entry.source == "kaggle"
                        else {}
                    ),
                    "status": status,
                    "done_bytes": view["done_bytes"],
                    "position_in_queue": view["position_in_queue"],
                    "license": entry.license,
                    "size_bytes": view["size_bytes"],
                    "file_count": len(dataset.files),
                    "url": entry.url
                    if (entry.url or "").startswith("https://")
                    else None,
                    "path": ds.kernel_path(dataset.id),
                    "downloaded_at": dataset.linked_at,
                    "requested_at": dataset.requested_at,
                    "files": [
                        {"path": p, "size": f.size if f else 0}
                        for p, f in (
                            (p, find_pool_file(entry, p))
                            for p in dataset.files[:PANEL_FILES_MAX]
                        )
                    ],
                    "error": dataset.error if status == "failed" else None,
                    "shared_with": view["shared_with"],
                    "origin": "downloaded",
                    "assistant_description": dataset.assistant_description,
                }
            )
        return rows + self.state.created.panel_rows(project_id), self.state.rev

    def take_notes(self, session_id: str) -> str | None:
        """The pending finish note for this chat's next turn, once; None if nothing finished."""
        return self.state.chat_notes.take(session_id)

    def drop_notes(self, session_id: str) -> None:
        """Forget a closed chat's notes."""
        self.state.chat_notes.drop(session_id)
