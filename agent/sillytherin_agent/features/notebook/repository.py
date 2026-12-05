"""Read and edit the notebooks in project folders."""

from pathlib import Path

import nbformat
from nbformat import NotebookNode

from sillytherin_agent import config
from sillytherin_agent.features.projects.constants import NOTEBOOK_FILE
from sillytherin_agent.features.projects.service import project_dir
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError
from sillytherin_agent.shared.notebook_files import write_notebook


def load_notebook(project_id: str, root: Path | None = None) -> NotebookNode:
    """Read notebook.ipynb."""
    root = config.workspace_root(root)
    path = project_dir(project_id, root) / NOTEBOOK_FILE
    if not path.is_file():
        raise WorkspaceError(ErrorCode.NOT_FOUND, "Unknown project.")
    with open(path, encoding="utf-8") as f:
        return nbformat.read(f, as_version=4)


def save_notebook(
    project_id: str, notebook: NotebookNode, root: Path | None = None
) -> None:
    """Atomically replace the notebook for this project."""
    path = project_dir(project_id, root) / NOTEBOOK_FILE
    write_notebook(path, notebook)
