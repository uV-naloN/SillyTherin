"""Spotting a failed cell the model may correct, and the hints that go with it."""

import ast

from nbformat import NotebookNode

from sillytherin_agent.features.notebook import rules as notebook_rules
from sillytherin_agent.features.notebook.models import RunResult
from sillytherin_agent.features.notebook.rules import require_repeatable_correction
from sillytherin_agent.features.notebook.service.outputs import (
    status_of,
    text_of,
)
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError


def defines_global(source: str, name: str) -> bool:
    """Recognize direct top-level definitions without evaluating notebook source."""
    try:
        statements = ast.parse(source).body
    except (SyntaxError, RecursionError):
        return False
    return any(name in defined_names(statement) for statement in statements)


def defined_names(statement: ast.stmt) -> set[str]:
    if isinstance(statement, ast.Assign):
        return {
            target.id for target in statement.targets if isinstance(target, ast.Name)
        }
    if (
        isinstance(statement, ast.AnnAssign)
        and statement.value is not None
        and isinstance(statement.target, ast.Name)
    ):
        return {statement.target.id}
    if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return {statement.name}
    if isinstance(statement, ast.Import):
        return {
            alias.asname or alias.name.split(".", 1)[0] for alias in statement.names
        }
    if isinstance(statement, ast.ImportFrom):
        return {
            alias.asname or alias.name for alias in statement.names if alias.name != "*"
        }
    return set()


def has_old_definition(
    notebook: NotebookNode, cell_id: str, generation: str, name: str
) -> bool:
    has_previous_definition = False
    for cell in notebook.cells:
        if cell.id == cell_id:
            return has_previous_definition
        if cell.cell_type != "code" or status_of(cell) != "done":
            continue
        if not defines_global(text_of(cell.source), name):
            continue
        previous_generation = notebook_rules.cell_kernel_generation(cell)
        if previous_generation == generation:
            return False
        has_previous_definition |= bool(previous_generation)
    return False


def require_correctable_cell(notebook: NotebookNode, cell_id: str, source: str) -> None:
    cell = notebook_rules.find_cell(notebook, cell_id)
    is_assistant_cell = (
        cell.metadata.get("sillytherin", {}).get("created_by") == "assistant"
    )
    if cell.cell_type != "code" or not is_assistant_cell or status_of(cell) != "error":
        raise WorkspaceError(
            ErrorCode.BAD_PAYLOAD,
            "Only a failed assistant-created code cell can be corrected.",
        )
    if notebook_rules.cell_kernel_generation(cell) is None:
        raise WorkspaceError(
            ErrorCode.STALE, "The failed cell changed; read the notebook again."
        )
    if len(source.encode("utf-8")) > notebook_rules.MAX_SOURCE_BYTES:
        raise WorkspaceError(ErrorCode.TOO_LARGE, "A cell can hold at most 100 KB.")
    if not source.strip():
        raise WorkspaceError(
            ErrorCode.BAD_PAYLOAD, "Replacement code must not be blank."
        )
    require_repeatable_correction(text_of(cell.source), source)


def dependency_error_hint(result: RunResult) -> str | None:
    error_name = result.error_name
    if error_name is None:
        error_name = next(
            (
                output.get("ename")
                for output in result.outputs
                if output.get("output_type") == "error"
            ),
            None,
        )
    if result.status != "error" or error_name not in {
        "NameError",
        "ModuleNotFoundError",
    }:
        return None
    return f"{error_name}: check the live bindings before correcting this step."
