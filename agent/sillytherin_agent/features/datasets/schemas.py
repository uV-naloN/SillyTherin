"""What the datasets panel and the dataset tools hand back: panel cards, download answers, record views."""

from typing import Literal, NotRequired, TypedDict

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


DatasetStatus = Literal[
    "queued", "downloading", "ready", "failed", "missing"
]  # missing is computed on read

DescribeNeed = Literal["write"]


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
