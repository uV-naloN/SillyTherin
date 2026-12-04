"""Finding the data files a project's code wrote, and comparing them with what is stored."""

import os
from dataclasses import replace
from pathlib import Path

from sillytherin_agent.config import CREATED_DATA_EXTENSIONS
from sillytherin_agent.features.datasets.models import (
    CreatedDataset,
    FileSnapshot,
    ScanChanges,
)
from sillytherin_agent.features.datasets.repository import project_datasets as ds
from sillytherin_agent.shared.errors import WorkspaceError

POOL_LINKS_DIR = (
    "datasets"  # files/datasets/: pool links, listed as downloaded datasets only
)


def has_scan_changes(changes: ScanChanges) -> bool:
    """False when the scan wrote nothing, so datasets_rev stays put."""
    return bool(changes.new_files or changes.resaved or changes.renamed)


def is_data_file(
    name: str, extensions: tuple[str, ...] = CREATED_DATA_EXTENSIONS
) -> bool:
    """True for Iris.csv, IRIS.CSV, a.csv.gz; False for plot.png, model.pkl, data."""
    lowered_name = name.lower()
    return any(lowered_name.endswith(extension) for extension in extensions)


def scan_data_files(
    files_dir: Path, extensions: tuple[str, ...] = CREATED_DATA_EXTENSIONS
) -> list[FileSnapshot]:
    """Every data file under files/, by stat only (never reads contents), in path order."""
    found: list[FileSnapshot] = []
    folders_to_visit: list[tuple[Path, str]] = [(files_dir, "")]
    while folders_to_visit:
        folder, relative_folder = folders_to_visit.pop()
        for entry in _listable_entries(folder, is_top_level=not relative_folder):
            relative_path = relative_folder + entry.name
            if entry.is_dir(follow_symlinks=False):
                folders_to_visit.append((Path(entry.path), relative_path + "/"))
            elif entry.is_file(follow_symlinks=False) and is_data_file(
                entry.name, extensions
            ):
                found.append(_snapshot_of(entry, relative_path))
    return sorted(found, key=lambda snapshot: snapshot.path)


def _listable_entries(folder: Path, is_top_level: bool) -> list[os.DirEntry]:
    """Entries the scan may look at: no symlinks, no hidden names, not the pool links."""
    try:
        with os.scandir(folder) as entries:
            return [
                entry
                for entry in entries
                if not entry.is_symlink()
                and not entry.name.startswith(".")
                and not (is_top_level and entry.name == POOL_LINKS_DIR)
                and _is_storable_path(entry.name)
            ]
    except (FileNotFoundError, NotADirectoryError, PermissionError):
        return []  # removed or locked while scanning: picked up by the next run


def _snapshot_of(entry: os.DirEntry, relative_path: str) -> FileSnapshot:
    stat = entry.stat(follow_symlinks=False)
    return FileSnapshot(
        path=relative_path,
        size_bytes=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        inode=stat.st_ino,
    )


def _is_storable_path(name: str) -> bool:
    """A name the database can hold and safe_relpath accepts (no backslash, not over PATH_MAX)."""
    try:
        return ds.safe_relpath(name) == name
    except WorkspaceError:
        return False


def compare_with_stored(
    stored: list[CreatedDataset], found: list[FileSnapshot]
) -> ScanChanges:
    """Sort what a scan found into new / re-saved / renamed (pure; no I/O)."""
    stored_by_path = {dataset.snapshot.path: dataset for dataset in stored}
    found_paths = {snapshot.path for snapshot in found}
    # A rename keeps the inode, size and mtime; requiring all three stops a reused inode taking over a card
    gone_by_identity = {
        _identity(dataset.snapshot): dataset
        for dataset in stored
        if dataset.snapshot.path not in found_paths
    }
    changes = ScanChanges()
    for snapshot in found:
        _classify(snapshot, stored_by_path, gone_by_identity, changes)
    return changes


def _classify(
    snapshot: FileSnapshot,
    stored_by_path: dict[str, CreatedDataset],
    gone_by_identity: dict[tuple[int, int, int], CreatedDataset],
    changes: ScanChanges,
) -> None:
    known = stored_by_path.get(snapshot.path)
    if known is not None:
        if known.snapshot != snapshot:
            changes.resaved.append(replace(known, snapshot=snapshot))
        return
    renamed_from = gone_by_identity.pop(_identity(snapshot), None)
    if renamed_from is not None:
        changes.renamed.append(replace(renamed_from, snapshot=snapshot))
        return
    changes.new_files.append(snapshot)


def _identity(snapshot: FileSnapshot) -> tuple[int, int, int]:
    return (snapshot.inode, snapshot.size_bytes, snapshot.mtime_ns)


def is_file_present(files_dir: Path, path: str) -> bool:
    """`ready` test: files/<path> is a regular file inside files/, and no part of it is a link."""
    target = path_with_no_linked_folder(files_dir, path)
    return target is not None and not target.is_symlink() and target.is_file()


def remove_created_file(files_dir: Path, path: str) -> int:
    """Delete files/<path> itself; a link there is unlinked, never followed. Returns the bytes freed.

    Nothing is touched when a folder on the way is a link: the file behind it isn't this project's.
    """
    target = path_with_no_linked_folder(files_dir, path)
    if target is None:
        return 0
    if target.is_symlink():
        target.unlink()
        return 0
    if not target.is_file():
        return 0
    freed_bytes = target.stat().st_size
    target.unlink()
    return freed_bytes


def path_with_no_linked_folder(files_dir: Path, path: str) -> Path | None:
    """files_dir/path, not resolved; None when the path is unsafe or a folder on the way is a symlink."""
    try:
        parts = ds.safe_relpath(path).split("/")
    except WorkspaceError:
        return None
    folder = files_dir
    for folder_name in parts[:-1]:
        folder = folder / folder_name
        if folder.is_symlink():
            return None
    return folder / parts[-1]
