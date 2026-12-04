"""Dataset plans, storage records, views for the panel and tools, and the dataset tables."""

from dataclasses import dataclass, field
from typing import Literal, NotRequired, TypedDict

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    Table,
    Text,
    UniqueConstraint,
    false,
)

from sillytherin_agent.db.base import metadata

DatasetPanelStatus = Literal["queued", "downloading", "ready", "failed", "missing"]

DatasetOrigin = Literal[
    "downloaded", "created"
]  # catalog download, or a file the project's code wrote


class DatasetFileProps(TypedDict):
    path: str  # relative to the dataset folder (the panel adds /work/datasets/<id>/)
    size: int  # bytes


class DatasetProps(TypedDict):
    """One card in the panel's Datasets tab."""

    id: str  # sent back in ds_delete / ds_cancel
    name: str  # row title
    source: str  # source badge (huggingface / zenodo)
    kaggle_ref: NotRequired[
        str
    ]  # canonical match key, only for a Kaggle card in this project
    status: DatasetPanelStatus  # badge while not ready; a ready row has no badge
    done_bytes: int | None  # progress bar while downloading
    position_in_queue: int | None  # "2nd in queue" while queued
    license: str | None  # chip while downloading, and in the details
    size_bytes: int  # "143.8 MB"
    file_count: int  # "· 1 file" when ready
    url: str | None  # source link in the details (only if https:)
    path: str  # copy-able /work/datasets/<id> path
    downloaded_at: str | None  # "added 2 h ago"
    requested_at: str  # sort by newest
    files: list[DatasetFileProps]  # file list and "Copy load code" (first 200)
    error: str | None  # red line when failed
    shared_with: (
        int  # other projects using the same pool entry; "Also used by N other projects"
    )
    origin: DatasetOrigin  # which card layout to use, catalog details or "Created by myself"
    assistant_description: (
        str | None
    )  # "Described by the assistant: …" line; None when the assistant wrote none


Source = Literal["huggingface", "zenodo", "link", "kaggle"]

DatasetStatus = Literal[
    "queued", "downloading", "ready", "failed", "missing"
]  # missing is computed on read

DescribeNeed = Literal["write"]


@dataclass
class PlannedFile:
    path: str  # safe relative path (datasets.store.safe_relpath)
    size: int  # bytes, from the catalog
    checksum: str | None  # "sha256:…" (HF LFS) / "md5:…" (Zenodo) / None
    url: str  # https download URL built from the catalog API, pinned to the revision; a link: the pasted URL
    size_is_known: bool = True  # False when a linked website sent no size; the real size is recorded at the end


@dataclass
class DatasetPlan:
    source: Source
    source_id: str  # HF repo id / Zenodo record id
    name: str  # HF card pretty_name or repo id; Zenodo title
    revision: str | None  # HF commit sha; None for Zenodo
    url: str  # landing page
    license: str | None
    files: list[PlannedFile]  # after the `files` filter
    description: str | None = (
        None  # the catalog's one-line description (≤ DESCRIPTION_MAX); None when it gave none
    )


class FileView(TypedDict):
    path: str  # /work/datasets/<id>/<file>
    size: int  # bytes


class DownloadStarted(TypedDict):
    dataset_id: str  # handle for dataset_list / dataset_delete / the panel
    status: DatasetStatus  # queued / downloading / ready (when everything was there)
    already_downloaded: bool  # nothing new was fetched
    position_in_queue: int  # 0 = running now; >0 = jobs ahead
    size_bytes: int  # total the project will have
    download_bytes: int  # what has to be downloaded now
    path: str  # /work/datasets/<id>
    files: list[FileView]
    license: str | None
    url: str | None
    note: str  # tells the model not to read the files yet
    from_pool: bool  # files were linked from the pool; nothing fetched for them


class DatasetRecordView(TypedDict):
    dataset_id: str
    name: str
    status: DatasetStatus
    done_bytes: int | None  # while downloading
    position_in_queue: int | None  # while queued
    size_bytes: int
    license: str | None
    url: str | None
    path: str  # /work/datasets/<id>
    files: list[str]  # first 50 /work/... paths
    file_count: int
    missing_files: list[str]
    downloaded_at: str | None
    error: str | None
    shared_with: int  # other projects using the same pool entry
    origin: DatasetOrigin  # tells the model a file was created in this project, not downloaded
    description: (
        str | None
    )  # the catalog's one-line description (downloads); None for created / link / older rows
    columns: (
        list[str] | None
    )  # created files' column names; [] = unknown; None for downloads
    assistant_description: (
        str | None
    )  # one line the assistant wrote after looking; shown as "described by the assistant"
    describe: (
        DescribeNeed | None
    )  # "write" when the row says nothing about itself (describe.py)
    load_code: str  # the same Python as the tab's "Copy load code" (load_code.py)


class DeleteResult(TypedDict):
    deleted: str  # dataset id
    freed_bytes: int  # 0 while other projects still use the pool entry
    still_used_by: int  # projects still using it after this delete


@dataclass(frozen=True)
class FileSnapshot:
    """What one scan saw of a data file: enough to spot a re-save or a rename."""

    path: str  # POSIX, relative to files/
    size_bytes: int
    mtime_ns: int  # changes on every save; part of the rename match
    inode: (
        int  # kept by a rename; with size and mtime it finds the card of a renamed file
    )


@dataclass
class CreatedDataset:
    """One created card, as stored."""

    id: str  # stored slug (file-iris-csv); kept on rename
    snapshot: FileSnapshot  # path, size, mtime, inode at the last scan that changed it
    first_seen_at: str  # ISO 8601 UTC, project_datasets.requested_at; sort order
    changed_at: str  # ISO 8601 UTC, project_datasets.linked_at; "added 2 h ago"
    columns: list[str] | None = (
        None  # column names from the file's start; None = not read yet, [] = none found
    )
    created_by: str | None = (
        None  # "assistant" / "user" (a cell run by either) or "upload"; None counts as an upload
    )
    assistant_description: str | None = (
        None  # one line the assistant wrote after looking at the file
    )


@dataclass
class ScanChanges:
    """What one scan found compared with the stored rows; computed without touching storage."""

    new_files: list[FileSnapshot] = field(default_factory=list)  # insert
    resaved: list[CreatedDataset] = field(
        default_factory=list
    )  # same id, new size/mtime
    renamed: list[CreatedDataset] = field(default_factory=list)  # same id, new path


@dataclass
class PoolFile:
    path: str  # relative to the pool entry folder; checked by safe_relpath
    size: int  # bytes, as the catalog declared it
    checksum: str | None  # "md5:…" / "sha256:…", or None when the catalog gives none
    ready: bool = False  # downloaded, verified and moved into the entry folder
    mtime_ns: int | None = None  # lets the app notice a file changed on disk


@dataclass
class PoolEntry:
    id: str  # "<dataset-id>@<first 7 of revision>" (Zenodo: the dataset id); pool folder name
    source: Source  # which catalog
    source_id: str  # stable key in that catalog
    revision: str | None  # HF commit hash; None for Zenodo
    name: str  # title for people
    url: str | None  # landing page
    license: str | None  # shown in the details
    files: list[PoolFile] = field(default_factory=list)
    created_at: str = ""  # ISO 8601 UTC; "downloaded …" in details
    description: str | None = (
        None  # the catalog's one-line description; the same for every project using it
    )


@dataclass
class Waiter:
    """One project waiting for a job: its own dataset id and chat."""

    dataset_id: str
    session_id: str
    paths: set[str]  # every file this project asked for in the job's entry
    switches_entry: bool = (
        False  # update: true to a new version; linked all at once when complete
    )


@dataclass
class DownloadRequest:
    """One dataset_download call."""

    project_id: str
    session_id: str
    source: Source
    source_id: str
    files: list[str] | None  # glob patterns; None = all files
    update: bool  # the user asked for the newest version
    pasted_links: frozenset[str] = (
        frozenset()
    )  # links found in the user's own messages of this chat


@dataclass
class RequestTarget:
    """What a request resolved to, before anything is written."""

    entry: PoolEntry  # the pool version the project will use (may be new, not yet in the index)
    plan: DatasetPlan  # the files asked for, at that version
    is_new_entry: bool


@dataclass
class DatasetsSettings:
    """config.toml [datasets], injected so tests can change limits."""

    min_free_disk_mb: int = 0  # extra disk always left free
    ask_above_mb: int = 200  # bigger downloads ask Download / Skip first
    max_files: int = 500  # files per request (count, not size)
    parallel_downloads: int = 2  # running at once, app-wide
    stall_timeout_seconds: float = 120  # fail when no data arrives this long


StoredStatus = Literal["queued", "downloading", "ready", "failed"]


@dataclass
class ProjectDataset:
    id: str  # generated slug, folder name under files/datasets/
    pool_entry: (
        str  # which pooled version this project uses; changes only with update: true
    )
    selection: (
        list[str] | None
    )  # every `files` pattern asked for so far; None = all files
    status: StoredStatus
    files: list[str] = field(
        default_factory=list
    )  # paths only; sizes and checksums live in the pool entry
    requested_at: str = ""  # ISO 8601 UTC; queue order
    linked_at: str | None = (
        None  # when this project got the files (may be long after the pool did)
    )
    error: str | None = None  # one-line reason when failed
    assistant_description: str | None = (
        None  # one line the assistant wrote for this project; cleared on update
    )


@dataclass(frozen=True)
class ViewFile:
    """One pool file a project may read."""

    entry_id: str  # pool folder name (checked by check_entry_id); also the folder name in the view
    path: str  # file inside the entry (checked by safe_relpath); the same path the project's link uses


SOURCES = ("huggingface", "zenodo", "link", "kaggle")
STORED_STATUSES = (
    "queued",
    "downloading",
    "ready",
    "failed",
)  # "missing" is computed, never stored
ORIGINS = (
    "downloaded",
    "created",
)  # catalog download, or a file the project's own code wrote
CREATED_PATH_MAX = 1024  # same limit as repository.project_datasets.PATH_MAX
CREATED_BY = (
    "assistant",
    "user",
    "upload",
)  # who added a created file: a cell run by either, or the user from outside; NULL counts as an upload
# A row is wholly one kind: a download linked to a pool entry, or a created file with its path and stat
ORIGIN_SHAPE = (
    "(origin = 'downloaded' AND pool_entry_pk IS NOT NULL AND path IS NULL)"
    " OR (origin = 'created' AND pool_entry_pk IS NULL AND path IS NOT NULL"
    f" AND size_bytes IS NOT NULL AND mtime_ns IS NOT NULL AND length(path) BETWEEN 1 AND {CREATED_PATH_MAX})"
)

pool_entries = Table(
    "pool_entries",
    metadata,
    Column("pk", Integer, primary_key=True),
    Column(
        "slug", Text, nullable=False, unique=True
    ),  # "<dataset-slug>@<rev7>": the pool folder name
    Column("source", Text, nullable=False),  # which catalog
    Column("source_id", Text, nullable=False),  # stable key in that catalog
    Column("revision", Text, nullable=True),  # HF commit hash; NULL for Zenodo
    Column("name", Text, nullable=False),  # title for people
    Column("url", Text, nullable=True),  # landing page
    Column("license", Text, nullable=True),
    Column(
        "description", Text, nullable=True
    ),  # the catalog's one-line description; NULL when it gave none
    Column(
        "created_at", Text, nullable=False, server_default=""
    ),  # newest-first order in find_entries
    CheckConstraint(f"source IN {SOURCES}", name="source_known"),
    Index(None, "source", "source_id"),  # find_entries, on every dataset request
)

pool_files = Table(
    "pool_files",
    metadata,
    Column("pk", Integer, primary_key=True),
    Column(
        "entry_pk",
        Integer,
        ForeignKey("pool_entries.pk", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("path", Text, nullable=False),  # relative to the entry folder
    Column("position", Integer, nullable=False),  # order of PoolEntry.files
    Column("size", BigInteger, nullable=False),  # bytes, as the catalog declared it
    Column("checksum", Text, nullable=True),  # "md5:…" / "sha256:…"
    Column(
        "ready", Boolean, nullable=False, server_default=false()
    ),  # verified and in the pool
    Column("mtime_ns", BigInteger, nullable=True),  # ≈1.8e18: needs 64 bits
    UniqueConstraint("entry_pk", "path"),
)

project_datasets = Table(
    "project_datasets",
    metadata,
    Column("pk", Integer, primary_key=True),
    Column(
        "project_pk",
        Integer,
        ForeignKey("projects.pk", ondelete="CASCADE"),
        nullable=False,
    ),
    Column(
        "slug", Text, nullable=False
    ),  # the dataset id; folder under files/datasets/
    # RESTRICT: a pool entry a project still uses can never be deleted; NULL for created files
    Column(
        "pool_entry_pk",
        Integer,
        ForeignKey("pool_entries.pk", ondelete="RESTRICT"),
        nullable=True,
    ),
    Column("position", Integer, nullable=False),  # order of the project's dataset list
    Column(
        "selection", JSON, nullable=True
    ),  # file patterns asked for; None = all files, [] stays []
    Column("status", Text, nullable=False),
    Column("requested_at", Text, nullable=False, server_default=""),  # queue order
    Column("linked_at", Text, nullable=True),
    Column("error", Text, nullable=True),  # one-line reason when failed
    Column(
        "origin", Text, nullable=False, server_default="downloaded"
    ),  # which kind of row
    Column(
        "path", Text, nullable=True
    ),  # created only: relative to files/ (kernel: /work/<path>)
    Column(
        "size_bytes", BigInteger, nullable=True
    ),  # created only: size at the last scan
    Column(
        "mtime_ns", BigInteger, nullable=True
    ),  # created only: spots a re-save without reading the file
    Column(
        "inode", BigInteger, nullable=True
    ),  # created only: a rename keeps it (rename match)
    Column(
        "columns", JSON, nullable=True
    ),  # created only: column names; NULL = not read yet, [] = none found
    Column(
        "assistant_description", Text, nullable=True
    ),  # one line the assistant wrote after looking at the data
    Column(
        "created_by", Text, nullable=True
    ),  # created only: "assistant", "user" (cell runs) or "upload"; NULL counts as an upload
    UniqueConstraint(
        "project_pk", "slug"
    ),  # unique within a project; the pool is shared
    UniqueConstraint(
        "project_pk", "path"
    ),  # one created card per path; NULLs (downloads) don't clash
    CheckConstraint(f"status IN {STORED_STATUSES}", name="status_known"),
    CheckConstraint(f"origin IN {ORIGINS}", name="origin_known"),
    CheckConstraint(ORIGIN_SHAPE, name="origin_shape"),
    CheckConstraint(
        f"created_by IS NULL OR created_by IN {CREATED_BY}", name="created_by_known"
    ),
    Index(
        None, "pool_entry_pk"
    ),  # projects_using / "used by" counts, and the RESTRICT check
)

project_dataset_files = Table(
    "project_dataset_files",
    metadata,
    Column("pk", Integer, primary_key=True),
    Column(
        "dataset_pk",
        Integer,
        ForeignKey("project_datasets.pk", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("position", Integer, nullable=False),  # order of ProjectDataset.files
    Column(
        "path", Text, nullable=False
    ),  # no FK to pool_files: a project may list files the pool lacks
    UniqueConstraint("dataset_pk", "position"),
    UniqueConstraint("dataset_pk", "path"),
)
