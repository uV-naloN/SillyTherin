"""Pure rules for workspace listings: no file-system access here."""

import dataclasses
import fnmatch
import json
import os
import re

from sillytherin_agent.features.workspace.constants import (
    LIST_MAX_ENTRIES,
    SPECIAL_FILES_NOTE,
)
from sillytherin_agent.features.workspace.models import WorkspaceListing
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError

OUTSIDE_MESSAGE = "No permission: that path is outside the open folder."
UNREADABLE_MESSAGE = "No permission: that folder can't be read."
FILE_TYPE_RE = re.compile(r"^[a-z0-9]{1,16}$")
UTF8_MAX_CHAR_BYTES = 4


def outside_error() -> WorkspaceError:
    return WorkspaceError(
        ErrorCode.NO_PERMISSION, OUTSIDE_MESSAGE, {"reason": "outside"}
    )


def unreadable_error() -> WorkspaceError:
    return WorkspaceError(
        ErrorCode.NO_PERMISSION, UNREADABLE_MESSAGE, {"reason": "unreadable"}
    )


def check_relative(path: str) -> str:
    """The path normalised to a relative folder, "" for the top."""
    if "\\" in path or "\x00" in path or path.startswith("/"):
        raise outside_error()
    parts = [part for part in path.split("/") if part not in ("", ".")]
    if ".." in parts:
        raise outside_error()
    return "/".join(parts)


def is_inside(root_real: str, target_real: str) -> bool:
    """Whether a real path is the root or under it, on a separator boundary (/w/lab-old is not in /w/lab)."""
    root = root_real.rstrip(os.sep) or os.sep
    return target_real == root or target_real.startswith(root.rstrip(os.sep) + os.sep)


def matches_pattern(name: str, pattern: str) -> bool:
    """Case-insensitive shell-style match on one name; "" matches everything."""
    return not pattern or fnmatch.fnmatchcase(name.lower(), pattern.lower())


def looks_like_text(head: bytes) -> bool:
    """Whether the first bytes of a file look like text: empty, no NUL, valid UTF-8 (a cut last character allowed)."""
    if b"\x00" in head:
        return False
    try:
        head.decode("utf-8")
        return True
    except UnicodeDecodeError as error:
        # only a character cut by the sniff limit may be incomplete
        return error.reason == "unexpected end of data" and (
            len(head) - error.start < UTF8_MAX_CHAR_BYTES
        )


def file_type(name: str) -> str:
    """The lower-case extension of a name ("tar.gz" gives "gz"), or "unknown"."""
    stem, dot, extension = name.lstrip(".").rpartition(".")
    extension = extension.lower()
    return extension if dot and stem and FILE_TYPE_RE.match(extension) else "unknown"


def listing_to_json(listing: WorkspaceListing) -> str:
    """The listing as the model reads it; empty fields left out, notes added when cut or holding special files."""
    entries = [
        {
            key: value
            for key, value in dataclasses.asdict(entry).items()
            if value is not None
            and value is not False
            or key == "text"
            and value is False
        }
        for entry in listing.entries
    ]
    result: dict[str, object] = {
        "root": listing.root_label,
        "path": listing.path,
        "pattern": listing.pattern,
        "entries": entries,
        "total": listing.total,
        "truncated": listing.truncated,
    }
    if listing.truncated:
        result["note"] = (
            f"Only the first {LIST_MAX_ENTRIES} of {listing.total} entries are shown. "
            'Call workspace_list again with a pattern, for example "*.py", to narrow it.'
        )
    if any(entry.kind == "other" for entry in listing.entries):
        result["special_note"] = SPECIAL_FILES_NOTE
    return json.dumps(result)


def step_line(listing: WorkspaceListing) -> str:
    """One line for the chat step: counts and the echoed pattern only, never names."""
    if listing.truncated:
        return f"Listed {len(listing.entries):,} of {listing.total:,} items."
    folders = sum(entry.path.endswith("/") for entry in listing.entries)
    files = len(listing.entries) - folders
    if not listing.pattern:
        return f"Listed {files} files and {folders} folders."
    counts = [
        f"{count} {noun}"
        for count, noun in ((files, "files"), (folders, "folders"))
        if count
    ]
    shown = " and ".join(counts) or "0 items"
    return f"Listed {shown} matching {' '.join(listing.pattern.split())}."
