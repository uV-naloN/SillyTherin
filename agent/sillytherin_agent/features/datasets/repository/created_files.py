"""Created datasets of a project: `project_datasets` rows with origin = 'created'.

A created dataset is a data file the project's own notebook code wrote into
files/ (seen by the kernel as /work/<path>). It has no pool entry and no
project_dataset_files rows; its path, size, mtime and inode live on the row
itself. This module only reads and writes those rows; the
rules (what counts, renames, safe delete) live in created.py.
"""

import logging
from pathlib import Path

from sqlalchemy import Connection, Row, delete, func, insert, select, update

from sillytherin_agent import config
from sillytherin_agent.db.engine import database_for
from sillytherin_agent.features.datasets.models import (
    CreatedDataset,
    FileSnapshot,
    project_datasets,
)
from sillytherin_agent.features.datasets.repository import project_datasets as ds
from sillytherin_agent.features.projects import service as project_service
from sillytherin_agent.features.projects.models import projects
from sillytherin_agent.shared.errors import WorkspaceError

log = logging.getLogger(__name__)

ORIGIN_CREATED = "created"
CREATED_ID_PREFIX = "file-"  # can't clash with catalog ids (hf-, zenodo-), so ds_delete routes by lookup
KERNEL_FILES_ROOT = "/work"  # how the kernel sees the project's files/
STORED_STATUS = (
    "ready"  # created rows are always stored ready; missing is computed on read
)


def make_created_id(path: str, taken_ids: set[str]) -> str:
    """file-<slug of path>, with -2, -3… when the project already has that id."""
    body = ds.slug_of(path) or "data"
    base = (CREATED_ID_PREFIX + body)[: ds.DATASET_ID_MAX].strip("-")
    candidate, suffix_number = base, 2
    while candidate in taken_ids:
        suffix = f"-{suffix_number}"
        candidate = base[: ds.DATASET_ID_MAX - len(suffix)].rstrip("-") + suffix
        suffix_number += 1
    return candidate


def kernel_file_path(path: str) -> str:
    """/work/<path>: the path the model, the card and the load code use."""
    return f"{KERNEL_FILES_ROOT}/{path}"


def load_created_datasets(
    project_id: str, root: Path | None = None
) -> list[CreatedDataset]:
    """The project's created rows in list order; a tampered row (unsafe path, bad id) is skipped and logged."""
    root = config.workspace_root(root)
    project_service.project_dir(
        project_id, root
    )  # NOT_FOUND for an id that isn't a safe slug
    query = (
        select(
            project_datasets.c.slug,
            project_datasets.c.path,
            project_datasets.c.size_bytes,
            project_datasets.c.mtime_ns,
            project_datasets.c.inode,
            project_datasets.c.requested_at,
            project_datasets.c.linked_at,
            project_datasets.c.columns,
            project_datasets.c.created_by,
            project_datasets.c.assistant_description,
        )
        .join(projects, projects.c.pk == project_datasets.c.project_pk)
        .where(
            projects.c.slug == project_id, project_datasets.c.origin == ORIGIN_CREATED
        )
        .order_by(project_datasets.c.position)
    )
    with database_for(root).connect() as connection:
        rows = connection.execute(query).all()
    datasets = (_created_dataset_from_row(row) for row in rows)
    return [dataset for dataset in datasets if dataset is not None]


def insert_created_dataset(
    project_id: str, dataset: CreatedDataset, root: Path | None = None
) -> None:
    """Add one created row (origin = 'created', no pool entry, status 'ready'), after every other row."""
    root = config.workspace_root(root)
    with database_for(root).begin() as connection:
        project_pk = ds.find_project_pk(connection, project_id)
        connection.execute(
            insert(project_datasets).values(
                project_pk=project_pk,
                slug=dataset.id,
                origin=ORIGIN_CREATED,
                position=_next_position(connection, project_pk),
                status=STORED_STATUS,
                requested_at=dataset.first_seen_at,
                linked_at=dataset.changed_at,
                **_snapshot_columns(dataset.snapshot),
                **_description_columns(dataset),
            )
        )


def update_created_dataset(
    project_id: str, dataset: CreatedDataset, root: Path | None = None
) -> None:
    """Store a new snapshot for an existing id: a re-save or a rename/move."""
    root = config.workspace_root(root)
    with database_for(root).begin() as connection:
        connection.execute(
            update(project_datasets)
            .where(*_created_row_of(connection, project_id, dataset.id))
            .values(
                linked_at=dataset.changed_at,
                **_snapshot_columns(dataset.snapshot),
                **_description_columns(dataset),
            )
        )


def delete_created_dataset(
    project_id: str, dataset_id: str, root: Path | None = None
) -> None:
    """Remove one created row; the file on disk is handled by created.py."""
    root = config.workspace_root(root)
    with database_for(root).begin() as connection:
        connection.execute(
            delete(project_datasets).where(
                *_created_row_of(connection, project_id, dataset_id)
            )
        )


def _snapshot_columns(snapshot: FileSnapshot) -> dict[str, object]:
    return {
        "path": snapshot.path,
        "size_bytes": snapshot.size_bytes,
        "mtime_ns": snapshot.mtime_ns,
        "inode": snapshot.inode,
    }


def _description_columns(dataset: CreatedDataset) -> dict[str, object]:
    """What the row says about the file's contents, and who created it."""
    return {
        "columns": dataset.columns,
        "created_by": dataset.created_by,
        "assistant_description": dataset.assistant_description,
    }


def _created_row_of(connection: Connection, project_id: str, dataset_id: str) -> tuple:
    """WHERE clauses for one created row of one project; a downloaded row with that id is never matched."""
    return (
        project_datasets.c.project_pk == ds.find_project_pk(connection, project_id),
        project_datasets.c.slug == dataset_id,
        project_datasets.c.origin == ORIGIN_CREATED,
    )


def _next_position(connection: Connection, project_pk: int) -> int:
    highest = connection.scalar(
        select(func.max(project_datasets.c.position)).where(
            project_datasets.c.project_pk == project_pk
        )
    )
    return 0 if highest is None else highest + 1


def _created_dataset_from_row(row: Row) -> CreatedDataset | None:
    """A CreatedDataset, or None (logged) when the row was edited into something unsafe."""
    has_valid_id = bool(ds.DATASET_ID_RE.match(row.slug)) and row.slug.startswith(
        CREATED_ID_PREFIX
    )
    if not has_valid_id or not _is_safe_path(row.path):
        log.warning(
            "Ignored a created dataset row that isn't valid: %r", str(row.slug)[:80]
        )
        return None
    snapshot = FileSnapshot(
        path=row.path,
        size_bytes=row.size_bytes,
        mtime_ns=row.mtime_ns,
        inode=row.inode or 0,
    )
    return CreatedDataset(
        id=row.slug,
        snapshot=snapshot,
        first_seen_at=row.requested_at,
        changed_at=row.linked_at or "",
        columns=row.columns,
        created_by=row.created_by,
        assistant_description=row.assistant_description,
    )


def _is_safe_path(path: str) -> bool:
    """Same rule as catalog file names: relative, no '..', no drive or backslash (datasets.store.safe_relpath)."""
    try:
        return ds.safe_relpath(path) == path
    except WorkspaceError:
        return False
