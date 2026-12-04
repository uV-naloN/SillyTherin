"""Reading a dataset id out of a Hugging Face or Zenodo page address or short ref."""

import fnmatch
import re
from urllib.parse import quote

from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError

HF_PART_RE = re.compile(r"^[A-Za-z0-9_.-]{1,96}$")


ZENODO_ID_RE = re.compile(r"^[0-9]{1,12}$")


AVAILABLE_FILES_MAX = 100


def bad_ref(
    message: str = "Not a dataset ref. Use the `ref` from dataset_search, e.g. hf:org/name or zenodo:123.",
) -> WorkspaceError:
    return WorkspaceError(ErrorCode.BAD_REF, message)


def _hf_id(owner: str, name: str) -> str:
    for part in (owner, name):
        if not HF_PART_RE.match(part) or part in (".", ".."):
            raise bad_ref()
    return f"{owner}/{name}"


def hf_id_from_page(segments: list[str]) -> str | None:
    """huggingface.co/datasets/<owner>/<name>[/...]"""
    if len(segments) >= 3 and segments[0] == "datasets":
        return _hf_id(segments[1], segments[2])
    return None


def hf_id_from_short_ref(rest: str) -> str:
    """hf:<owner>/<name>"""
    owner, slash, name = rest.partition("/")
    if not slash or "/" in name:
        raise bad_ref()
    return _hf_id(owner, name)


def zenodo_id_from_page(segments: list[str]) -> str | None:
    """zenodo.org/records/<id> (or the older /record/<id>)"""
    if (
        len(segments) >= 2
        and segments[0] in ("records", "record")
        and ZENODO_ID_RE.match(segments[1])
    ):
        return segments[1]
    return None


def zenodo_id_from_short_ref(rest: str) -> str:
    """zenodo:<id>"""
    if not ZENODO_ID_RE.match(rest):
        raise bad_ref()
    return rest


def match_files(names: list[str], patterns: list[str] | None) -> list[str]:
    """Names matching any glob pattern (on the full path or the file name); all names when patterns is None."""
    if patterns is None:
        return list(names)
    return [
        n
        for n in names
        if any(
            fnmatch.fnmatchcase(n, p) or fnmatch.fnmatchcase(n.rsplit("/", 1)[-1], p)
            for p in patterns
        )
    ]


def no_files(names: list[str]) -> WorkspaceError:
    return WorkspaceError(
        ErrorCode.NO_FILES,
        "No files match that selection."
        if names
        else "This dataset has no downloadable files.",
        {"available_files": names[:AVAILABLE_FILES_MAX]},
    )


def too_many(max_files: int) -> WorkspaceError:
    return WorkspaceError(
        ErrorCode.TOO_MANY_FILES,
        f'More than {max_files} files. Pass `files` (names or patterns like "*.csv") to pick fewer.',
        {"max_files": max_files},
    )


def hf_file_url(repo_id: str, revision: str | None, path: str) -> str:
    return f"https://huggingface.co/datasets/{repo_id}/resolve/{revision}/{quote(path)}"


def zenodo_file_url(record_id: str, _revision: str | None, path: str) -> str:
    return f"https://zenodo.org/api/records/{record_id}/files/{quote(path)}/content"
