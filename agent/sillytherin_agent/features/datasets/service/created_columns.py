"""Reading the column names of a created data file."""

import csv
import gzip
import json
import os
import stat
from pathlib import Path
from typing import BinaryIO

from sillytherin_agent.features.datasets.service.created_scan import (
    path_with_no_linked_folder,
)

ELLIPSIS = "…"


COLUMNS_READ_MAX_BYTES = (
    64 * 1024
)  # text files: at most this much (after decompressing) is read for the header


COLUMNS_MAX = 50  # column names kept per file


COLUMN_NAME_MAX_CHARS = 60  # per column name


def read_columns(files_dir: Path, path: str) -> list[str]:
    """Column names of files/<path>, or [] when none can be read; never raises.

    CSV / TSV (also .gz): the first line. JSON / JSONL: the keys of the first
    record. Parquet: the schema from the footer (pyarrow). .xlsx: the first row
    of the first sheet (openpyxl, read-only). .xls and anything else: [].
    """
    target = path_with_no_linked_folder(files_dir, path)
    if target is None:
        return []
    try:
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return []  # a link (ELOOP), gone, or locked
    try:
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return []
            names = _names_from(handle, path.lower())
    except Exception:  # noqa: BLE001 — a broken or hostile file must never break the scan
        return []
    return _clean_names(names)


def _names_from(handle: BinaryIO, lowered_path: str) -> list:
    """Raw column names from an open file, by its suffix."""
    if lowered_path.endswith((".csv", ".tsv", ".csv.gz", ".tsv.gz")):
        stream = (
            gzip.GzipFile(fileobj=handle) if lowered_path.endswith(".gz") else handle
        )
        line = _first_line(stream)
        delimiter = "\t" if ".tsv" in lowered_path else ","
        return next(csv.reader([line], delimiter=delimiter), []) if line else []
    if lowered_path.endswith(".jsonl"):
        line = _first_line(handle)
        record = json.loads(line) if line.strip() else None
        return list(record) if isinstance(record, dict) else []
    if lowered_path.endswith(".json"):
        return _json_first_record_keys(
            handle.read(COLUMNS_READ_MAX_BYTES).decode("utf-8", "replace")
        )
    if lowered_path.endswith(".parquet"):
        import pyarrow.parquet as pq  # only the footer is read

        return list(pq.read_schema(handle).names)
    if lowered_path.endswith(".xlsx"):
        return _xlsx_first_row(handle)
    return []


def _first_line(stream) -> str:
    """The first line within COLUMNS_READ_MAX_BYTES; "" when none ends there (one huge line) or the file is empty."""
    data = stream.read(COLUMNS_READ_MAX_BYTES + 1)
    end = data.find(b"\n")
    if end == -1:
        if len(data) > COLUMNS_READ_MAX_BYTES:
            return ""
        end = len(data)
    return data[:end].decode("utf-8", "replace").lstrip("\ufeff").rstrip("\r")


def _json_first_record_keys(text: str) -> list:
    """Keys of the first object in a JSON array of records, or of a top-level object; [] otherwise."""
    text = text.lstrip("\ufeff \t\r\n")
    decoder = json.JSONDecoder()
    if text.startswith("["):
        record, _ = decoder.raw_decode(text[1:].lstrip())
    else:
        record, _ = decoder.raw_decode(text)
    return list(record) if isinstance(record, dict) else []


def _xlsx_first_row(handle: BinaryIO) -> list:
    import openpyxl  # read-only mode streams rows; only row 1 is asked for

    workbook = openpyxl.load_workbook(handle, read_only=True, data_only=True)
    try:
        first_row = next(
            workbook.worksheets[0].iter_rows(min_row=1, max_row=1, values_only=True), ()
        )
    finally:
        workbook.close()
    return [value for value in first_row if value is not None]


def _clean_names(names: list) -> list[str]:
    """One printable line per name, ≤ COLUMN_NAME_MAX_CHARS, empty ones dropped, at most COLUMNS_MAX."""
    cleaned = []
    for name in names:
        text = " ".join(
            "".join(c if c.isprintable() else " " for c in str(name)).split()
        )
        if len(text) > COLUMN_NAME_MAX_CHARS:
            text = text[: COLUMN_NAME_MAX_CHARS - 1] + ELLIPSIS
        if text:
            cleaned.append(text)
    return cleaned[:COLUMNS_MAX]
