"""Editing a notebook's cells and the app's own cell and notebook metadata."""

from typing import Literal

import nbformat
from nbformat import NotebookNode

from sillytherin_agent.features.notebook.schemas import CellType
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError

MAX_SOURCE_BYTES = 100 * 1024
Direction = Literal["up", "down"]
CELL_TYPES = ("code", "markdown")
DIRECTIONS = ("up", "down")


def get_version(nb: NotebookNode) -> int:
    """metadata.sillytherin.version (0 for a new notebook)."""
    return int(nb.metadata.get("sillytherin", {}).get("version", 0))


def bump_version(nb: NotebookNode) -> int:
    """Add 1 to the version and return it."""
    meta = nb.metadata.setdefault("sillytherin", {})
    meta["version"] = get_version(nb) + 1
    return meta["version"]


def mark_assistant_cell(cell: NotebookNode) -> None:
    cell.metadata.setdefault("sillytherin", {})["created_by"] = "assistant"


def record_kernel_generation(cell: NotebookNode, generation: str) -> None:
    cell.metadata.setdefault("sillytherin", {})["kernel_generation"] = generation


def cell_kernel_generation(cell: NotebookNode) -> str | None:
    return cell.metadata.get("sillytherin", {}).get("kernel_generation")


def clear_kernel_generation(cell: NotebookNode) -> None:
    cell.metadata.get("sillytherin", {}).pop("kernel_generation", None)


def find_cell(nb: NotebookNode, cell_id: str) -> NotebookNode:
    """The cell with this id; NOT_FOUND otherwise."""
    for cell in nb.cells:
        if cell.get("id") == cell_id:
            return cell
    raise WorkspaceError(ErrorCode.NOT_FOUND, "That cell no longer exists.")


def _index(nb: NotebookNode, cell_id: str) -> int:
    return nb.cells.index(find_cell(nb, cell_id))


def add_cell(
    nb: NotebookNode, cell_type: CellType, after_id: str | None
) -> NotebookNode:
    """Insert an empty cell after `after_id`, or at the end; return it."""
    if cell_type not in CELL_TYPES:
        raise WorkspaceError(ErrorCode.BAD_TYPE, "Cells are code or notes.")
    position = len(nb.cells) if after_id is None else _index(nb, after_id) + 1
    cell = (
        nbformat.v4.new_code_cell("")
        if cell_type == "code"
        else nbformat.v4.new_markdown_cell("")
    )
    nb.cells.insert(position, cell)
    return cell


def update_cell(nb: NotebookNode, cell_id: str, source: str) -> None:
    """Replace a cell's source."""
    cell = find_cell(nb, cell_id)
    if len(source.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise WorkspaceError(ErrorCode.TOO_LARGE, "A cell can hold at most 100 KB.")
    if cell.source != source:
        clear_kernel_generation(cell)
    cell.source = source


def delete_cell(nb: NotebookNode, cell_id: str) -> None:
    nb.cells.pop(_index(nb, cell_id))


def move_cell(nb: NotebookNode, cell_id: str, direction: Direction) -> None:
    """Move one place up or down; moving past either end does nothing."""
    if direction not in DIRECTIONS:
        raise WorkspaceError(ErrorCode.BAD_PAYLOAD, "Cells move up or down.")
    i = _index(nb, cell_id)
    j = i - 1 if direction == "up" else i + 1
    if 0 <= j < len(nb.cells):
        nb.cells[i], nb.cells[j] = nb.cells[j], nb.cells[i]


def reorder_cell(nb: NotebookNode, cell_id: str, before_id: str | None = None) -> None:
    """Move a cell to just before `before_id`, or to the end when it is None."""
    i = _index(nb, cell_id)
    if before_id == cell_id:
        return
    j = len(nb.cells) if before_id is None else _index(nb, before_id)
    cell = nb.cells.pop(i)
    if j > i:
        j -= 1
    nb.cells.insert(j, cell)


def duplicate_cell(nb: NotebookNode, cell_id: str) -> NotebookNode:
    """Copy a cell's type and source right below it; outputs start empty."""
    cell = find_cell(nb, cell_id)
    if cell.cell_type == "code":
        new = nbformat.v4.new_code_cell(cell.source)
    else:
        new = nbformat.v4.new_markdown_cell(cell.source)
    nb.cells.insert(_index(nb, cell_id) + 1, new)
    return new


def clear_cell_outputs(nb: NotebookNode, cell_id: str) -> None:
    """Clear one code cell's outputs and run number; keep its source."""
    cell = find_cell(nb, cell_id)
    if cell.cell_type != "code":
        raise WorkspaceError(ErrorCode.NOT_CODE, "Notes don't have outputs.")
    cell.outputs = []
    cell.execution_count = None
    clear_kernel_generation(cell)
    cell.metadata.get("sillytherin", {}).pop("status", None)


def clear_outputs(nb: NotebookNode) -> None:
    """Clear outputs and run numbers of all code cells; keep sources."""
    for cell in nb.cells:
        if cell.cell_type == "code":
            cell.outputs = []
            cell.execution_count = None
            clear_kernel_generation(cell)
            cell.metadata.get("sillytherin", {}).pop("status", None)
