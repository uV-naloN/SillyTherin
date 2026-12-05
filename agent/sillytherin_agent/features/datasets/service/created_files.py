"""Data files the project's own notebook code wrote, shown as datasets.

After every cell run the project's files/ folder is scanned: data files
(CREATED_DATA_EXTENSIONS) get a card, a re-save updates it, a rename
keeps it, and a file that's gone shows `missing`. The scan never
follows a symlink and skips hidden entries and the top-level datasets/ folder,
where the pool links live. Delete removes the file
itself, never a link target.

Storage goes through created_store.py.
or reads the chat; the run lock and the clock are injected (DIP)."""

import asyncio
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from sillytherin_agent import config
from sillytherin_agent.config import CREATED_DATA_EXTENSIONS
from sillytherin_agent.features.datasets.models import CreatedDataset, ScanChanges
from sillytherin_agent.features.datasets.repository import created_files as cds
from sillytherin_agent.features.datasets.repository import project_datasets as ds
from sillytherin_agent.features.datasets.rules import describe_need, load_code
from sillytherin_agent.features.datasets.schemas import DatasetPanelStatus, DatasetProps
from sillytherin_agent.features.datasets.service.created_columns import (
    ELLIPSIS,
    read_columns,
)
from sillytherin_agent.features.datasets.service.created_scan import (
    compare_with_stored,
    has_scan_changes,
    is_file_present,
    remove_created_file,
    scan_data_files,
)
from sillytherin_agent.features.projects import constants as project_constants
from sillytherin_agent.features.projects import service as project_service
from sillytherin_agent.shared.clock import utc_now
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError

CreatedBy = Literal[
    "assistant", "user", "upload"
]  # a cell run by either, or put in by the user (no run)


if TYPE_CHECKING:
    from sillytherin_agent.features.datasets.schemas import DatasetRecordView


RunLockFor = Callable[[str], asyncio.Lock]  # project_id -> its notebook run lock


Clock = Callable[[], str]  # ISO 8601 UTC now


NOTICE_NAME_MAX_CHARS = 80  # per file name in the toast


CREATED_SOURCE = "created"  # DatasetProps.source; the panel shows "Created by myself"


def missing_notice(names: list[str]) -> str:
    """The missing-files toast text, one line, names capped."""
    shown_names = [_one_line_name(name) for name in names]
    if len(shown_names) == 1:
        return (
            f"{shown_names[0]} was deleted or renamed and can't be found. "
            "Its card in the Datasets tab shows missing until you delete it."
        )
    return (
        f"{len(shown_names)} created files were deleted or renamed and can't be found: {', '.join(shown_names)}. "
        "Their cards in the Datasets tab show missing until you delete them."
    )


def _one_line_name(name: str) -> str:
    printable_name = "".join(character for character in name if character.isprintable())
    if len(printable_name) <= NOTICE_NAME_MAX_CHARS:
        return printable_name
    return printable_name[: NOTICE_NAME_MAX_CHARS - 1] + ELLIPSIS


class CreatedDatasets:
    """The only place that lists, syncs or deletes created datasets."""

    def __init__(
        self,
        root: Path | None = None,
        extensions: tuple[str, ...] = CREATED_DATA_EXTENSIONS,
        run_lock: RunLockFor | None = None,
        clock: Clock = utc_now,
    ):
        root = config.workspace_root(root)
        self.root = root
        self.extensions = extensions
        self.run_lock = run_lock
        self.clock = clock
        self._own_locks: dict[
            str, asyncio.Lock
        ] = {}  # used only when no run lock was injected (tests)

    def sync(self, project_id: str, by: CreatedBy | None = None) -> bool:
        """Scan files/ and store what changed; True when any row changed (bump datasets_rev).

        `by` is whose run just ended; None (a scan with no run, e.g. a chat opening) means
        new files were put there by the user: uploads.
        """
        stored = cds.load_created_datasets(project_id, self.root)
        changes = compare_with_stored(
            stored, scan_data_files(self._files_dir(project_id), self.extensions)
        )
        self._store_changes(project_id, stored, changes, by or "upload")
        filled = self._fill_missing_columns(project_id, stored, changes)
        return has_scan_changes(changes) or filled

    def panel_rows(self, project_id: str) -> list[DatasetProps]:
        """Created cards for NotebookProps.datasets: origin 'created', source 'created', no licence/url/shared."""
        return [
            self._panel_row(project_id, dataset)
            for dataset in cds.load_created_datasets(project_id, self.root)
        ]

    def model_views(self, project_id: str) -> "list[DatasetRecordView]":
        """Created rows for dataset_list: path /work/<path>, missing_files when gone."""
        return [
            self._model_view(project_id, dataset)
            for dataset in cds.load_created_datasets(project_id, self.root)
        ]

    def owns(self, project_id: str, dataset_id: str) -> bool:
        """True when this id is one of the project's created datasets (routes ds_delete)."""
        return self._find(project_id, dataset_id) is not None

    async def delete(self, project_id: str, dataset_id: str) -> int:
        """Remove the file and its card; a link is unlinked, never followed. Returns the bytes freed."""
        # Under the run lock no cell can swap the file for a link between the check and the unlink
        async with self._lock_for(project_id):
            dataset = self._find(project_id, dataset_id)
            if dataset is None:
                raise WorkspaceError(ErrorCode.NOT_FOUND, "Unknown dataset.")
            freed_bytes = remove_created_file(
                self._files_dir(project_id), dataset.snapshot.path
            )
            cds.delete_created_dataset(project_id, dataset_id, self.root)
        return freed_bytes

    def save_description(self, project_id: str, dataset_id: str, text: str) -> None:
        """Store the assistant's one-line description on one created row of this project."""
        dataset = self._find(project_id, dataset_id)
        if dataset is None:
            raise WorkspaceError(ErrorCode.NOT_FOUND, "Unknown dataset.")
        cds.update_created_dataset(
            project_id, replace(dataset, assistant_description=text), self.root
        )

    def missing_names(self, project_id: str) -> list[str]:
        """Paths of created files that can't be found, for the missing-files toast."""
        files_dir = self._files_dir(project_id)
        return [
            dataset.snapshot.path
            for dataset in cds.load_created_datasets(project_id, self.root)
            if not is_file_present(files_dir, dataset.snapshot.path)
        ]

    # ---- helpers ----

    def _files_dir(self, project_id: str) -> Path:
        return (
            project_service.project_dir(project_id, self.root)
            / project_constants.FILES_DIR
        )

    def _find(self, project_id: str, dataset_id: str) -> CreatedDataset | None:
        if not isinstance(dataset_id, str):
            return None
        return next(
            (
                d
                for d in cds.load_created_datasets(project_id, self.root)
                if d.id == dataset_id
            ),
            None,
        )

    def _lock_for(self, project_id: str) -> asyncio.Lock:
        if self.run_lock is not None:
            return self.run_lock(project_id)
        return self._own_locks.setdefault(project_id, asyncio.Lock())

    def _store_changes(
        self,
        project_id: str,
        stored: list[CreatedDataset],
        changes: ScanChanges,
        by: CreatedBy,
    ) -> None:
        """New files get their columns and who made them; a re-save re-reads the columns and drops the
        assistant's note (it described the old contents); a rename keeps both without reading the file."""
        now = self.clock()
        files_dir = self._files_dir(project_id)
        taken_ids = {dataset.id for dataset in stored}
        for snapshot in changes.new_files:
            dataset_id = cds.make_created_id(snapshot.path, taken_ids)
            taken_ids.add(dataset_id)
            dataset = CreatedDataset(
                dataset_id,
                snapshot,
                now,
                now,
                columns=read_columns(files_dir, snapshot.path),
                created_by=by,
            )
            cds.insert_created_dataset(project_id, dataset, self.root)
        for dataset in changes.resaved:
            columns = read_columns(files_dir, dataset.snapshot.path)
            resaved = replace(
                dataset, changed_at=now, columns=columns, assistant_description=None
            )
            cds.update_created_dataset(project_id, resaved, self.root)
        for dataset in changes.renamed:
            cds.update_created_dataset(
                project_id, replace(dataset, changed_at=now), self.root
            )

    def _fill_missing_columns(
        self, project_id: str, stored: list[CreatedDataset], changes: ScanChanges
    ) -> bool:
        """Rows stored before column names existed (columns None) are read once; True when any was filled."""
        changed_ids = {dataset.id for dataset in changes.resaved + changes.renamed}
        files_dir = self._files_dir(project_id)
        filled = False
        for dataset in stored:
            if (
                dataset.columns is None
                and dataset.id not in changed_ids
                and is_file_present(files_dir, dataset.snapshot.path)
            ):
                cds.update_created_dataset(
                    project_id,
                    replace(
                        dataset, columns=read_columns(files_dir, dataset.snapshot.path)
                    ),
                    self.root,
                )
                filled = True
        return filled

    def _status(self, project_id: str, dataset: CreatedDataset) -> DatasetPanelStatus:
        return (
            "ready"
            if is_file_present(self._files_dir(project_id), dataset.snapshot.path)
            else "missing"
        )

    def _panel_row(self, project_id: str, dataset: CreatedDataset) -> DatasetProps:
        snapshot = dataset.snapshot
        return {
            "id": dataset.id,
            "name": _display_name(snapshot.path),
            "source": CREATED_SOURCE,
            "status": self._status(project_id, dataset),
            "done_bytes": None,
            "position_in_queue": None,
            "license": None,
            "size_bytes": snapshot.size_bytes,
            "file_count": 1,
            "url": None,
            "path": cds.kernel_file_path(snapshot.path),
            "downloaded_at": dataset.changed_at,
            "requested_at": dataset.first_seen_at,
            "files": [
                {"path": _display_name(snapshot.path), "size": snapshot.size_bytes}
            ],
            "error": None,
            "shared_with": 0,
            "origin": "created",
            "assistant_description": dataset.assistant_description,
        }

    def _model_view(
        self, project_id: str, dataset: CreatedDataset
    ) -> "DatasetRecordView":
        status = self._status(project_id, dataset)
        kernel_path = cds.kernel_file_path(dataset.snapshot.path)
        view: DatasetRecordView = {
            "dataset_id": dataset.id,
            "name": _display_name(dataset.snapshot.path),
            "status": status,
            "done_bytes": None,
            "position_in_queue": None,
            "size_bytes": dataset.snapshot.size_bytes,
            "license": None,
            "url": None,
            "path": kernel_path,
            "files": [kernel_path],
            "file_count": 1,
            "missing_files": [kernel_path] if status == "missing" else [],
            "downloaded_at": dataset.changed_at,
            "error": None,
            "shared_with": 0,
            "origin": "created",
            "description": None,
            "columns": dataset.columns,
            "assistant_description": dataset.assistant_description,
        }
        view["describe"] = describe_need(view)
        view["load_code"] = load_code(view)
        return view


def _display_name(path: str) -> str:
    """The file's own name, capped like catalog names (NAME_MAX)."""
    return path.rsplit("/", 1)[-1][: ds.NAME_MAX]
