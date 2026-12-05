"""Read, create, and locate workspaces stored on disk."""

import logging
import re
import unicodedata
from pathlib import Path

import nbformat
from nbformat import NotebookNode
from sqlalchemy import Connection, Row, insert, select

from sillytherin_agent import config
from sillytherin_agent.db.engine import database_for
from sillytherin_agent.features.projects.constants import (
    FALLBACK_ID,
    FILES_DIR,
    NOTEBOOK_FILE,
    PROJECT_ID_MAX,
    PROJECT_ID_RE,
    PROJECT_NAME_MAX,
)
from sillytherin_agent.features.projects.models import Project, projects
from sillytherin_agent.shared.clock import utc_now
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError
from sillytherin_agent.shared.notebook_files import write_notebook

log = logging.getLogger(__name__)


def slugify(name: str) -> str:
    """Turn a display name into a project id: "Tokyo Housing!!" -> "tokyo-housing"."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    slug = slug[:PROJECT_ID_MAX].strip("-")
    return slug or FALLBACK_ID


def project_dir(project_id: str, root: Path | None = None) -> Path:
    """Folder of a project, guaranteed to be inside `root`."""
    root = config.workspace_root(root)
    if not isinstance(project_id, str) or not PROJECT_ID_RE.match(project_id):
        raise WorkspaceError(ErrorCode.NOT_FOUND, "Unknown project.")
    base = Path(root).resolve()
    folder = (base / project_id).resolve()
    if folder.parent != base:
        raise WorkspaceError(ErrorCode.NOT_FOUND, "Unknown project.")
    return folder


def _is_taken(project_id: str, root: Path, connection: Connection) -> bool:
    """A row or a leftover folder has this id; a folder is never reused."""
    has_row = (
        connection.scalar(select(projects.c.pk).where(projects.c.slug == project_id))
        is not None
    )
    return has_row or (Path(root) / project_id).exists()


def _unique_id(base: str, root: Path, connection: Connection) -> str:
    if not _is_taken(base, root, connection):
        return base
    n = 2
    while True:
        suffix = f"-{n}"
        candidate = base[: PROJECT_ID_MAX - len(suffix)].rstrip("-") + suffix
        if not _is_taken(candidate, root, connection):
            return candidate
        n += 1


def _new_notebook() -> NotebookNode:
    nb = nbformat.v4.new_notebook()
    nb.metadata["kernelspec"] = {
        "name": "python3",
        "display_name": "Python 3",
        "language": "python",
    }
    nb.metadata["sillytherin"] = {"version": 0}
    return nb


def create_project(
    name: str, root: Path | None = None, project_id: str | None = None
) -> Project:
    """Insert the row, then create the folder, an empty notebook and files/ (one transaction)."""
    root = config.workspace_root(root)
    name = (name or "").strip()
    if not name or len(name) > PROJECT_NAME_MAX:
        raise WorkspaceError(
            ErrorCode.BAD_NAME,
            f"Project names must be 1-{PROJECT_NAME_MAX} characters.",
        )
    Path(root).mkdir(parents=True, exist_ok=True)
    with database_for(root).begin() as connection:  # a failed folder rolls the row back
        pid = project_id or _unique_id(slugify(name), root, connection)
        folder = project_dir(pid, root)
        project = Project(pid, name, utc_now())
        connection.execute(
            insert(projects).values(
                slug=project.id, name=project.name, created_at=project.created_at
            )
        )
        folder.mkdir(exist_ok=False)  # never reuse an existing folder
        (folder / FILES_DIR).mkdir()
        write_notebook(folder / NOTEBOOK_FILE, _new_notebook())
    return project


def list_projects(root: Path | None = None) -> list[Project]:
    """All projects, for the project bar, sorted by name."""
    root = config.workspace_root(root)
    if not Path(root).is_dir():
        return []
    with database_for(root).connect() as connection:
        rows = connection.execute(
            select(projects.c.slug, projects.c.name, projects.c.created_at)
        ).all()
    listed = [
        project
        for project in (_project_from_row(row) for row in rows)
        if project is not None
    ]
    return sorted(listed, key=lambda p: (p.name.lower(), p.id))


def get_project(project_id: str, root: Path | None = None) -> Project:
    """One project; NOT_FOUND if it doesn't exist."""
    root = config.workspace_root(root)
    project_dir(project_id, root)  # NOT_FOUND for an id that isn't a safe slug
    with database_for(root).connect() as connection:
        row = connection.execute(
            select(projects.c.slug, projects.c.name, projects.c.created_at).where(
                projects.c.slug == project_id
            )
        ).first()
    project = _project_from_row(row) if row is not None else None
    if project is None:
        raise WorkspaceError(ErrorCode.NOT_FOUND, "Unknown project.")
    return project


def _project_from_row(row: Row) -> Project | None:
    """A Project, or None (logged) when the row was edited into something unsafe."""
    if not PROJECT_ID_RE.match(row.slug):
        log.warning("Ignored a project row with an unsafe id: %r", row.slug[:80])
        return None
    return Project(row.slug, row.name or row.slug, row.created_at or "")
