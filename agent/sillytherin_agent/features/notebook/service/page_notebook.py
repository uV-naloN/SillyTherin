"""The notebook open in the user's JupyterLab, as the agent's tools see it.

It answers the same three calls as `NotebookService` (read, run a new cell, correct a failed cell), but every
call is a request to the page, which edits and runs the cell in the user's own notebook. The text the model
reads has the same shape as for the built-in notebook; the kernel, its files and its sandbox are the user's.
"""

from collections.abc import Awaitable, Callable
from typing import Any

from sillytherin_agent import config
from sillytherin_agent.features.notebook.service.model_context import (
    MODEL_CELL_OUTPUT_MAX_CHARS,
    MODEL_OUTPUT_MAX_CHARS,
    TRUNCATION_NOTICE_MAX_CHARS,
    fit_notebook_context,
)
from sillytherin_agent.features.notebook.service.outputs import trim
from sillytherin_agent.features.notebook.service.runs import NotebookRunOutcome
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError

PageCall = Callable[
    [str, dict[str, Any]], Awaitable[dict[str, Any]]
]  # (operation, arguments) -> the page's answer
RUN_LABELS = {
    "done": "out",
    "error": "error",
    "interrupted": "interrupted",
    "timeout": "timed out",
}
NO_BINDINGS_NOTE = "Live bindings: not shown for the JupyterLab notebook; read earlier cells for names."


def outputs_text(outputs: list[dict[str, Any]]) -> str:
    """Outputs as plain text; an image is named, never sent."""
    parts = [
        "[image]" if o.get("kind") == "image" else str(o.get("text", "")).rstrip("\n")
        for o in outputs
    ]
    return "\n".join(p for p in parts if p)


def render_page_cell(cell: dict[str, Any], version: int) -> str:
    source = str(cell.get("source", ""))
    if cell.get("type") == "markdown":
        return f"[note]\n{source}"
    count = cell.get("execution_count")
    output = outputs_text(cell.get("outputs", []))
    shown = (
        f"\n--- output ---\n{trim(output, MODEL_CELL_OUTPUT_MAX_CHARS)}"
        if output
        else ""
    )
    status = cell.get("status", "idle")
    return f"[cell{f', run {count}' if count else ', not run'}]\n{source}{shown}\n[id={cell.get('id')} version={version} {status}]"


def render_page_run(result: dict[str, Any]) -> str:
    status = result.get("status", "done")
    label = RUN_LABELS.get(status, "out")
    metadata = (
        f"\nCell id: {result.get('cell_id')}; notebook version: {result.get('version')}"
    )
    text = outputs_text(result.get("outputs", [])) or "(no output)"
    body = trim(
        f"[cell {result.get('execution_count')}] {label}: {text}",
        MODEL_OUTPUT_MAX_CHARS - len(metadata) - TRUNCATION_NOTICE_MAX_CHARS,
    )
    return body + metadata


class PageNotebook:
    """`NotebookAccess` for the notebook open in JupyterLab; `call` carries each request to the page."""

    def __init__(self, call: PageCall) -> None:
        self._call = call

    async def read_for_model(
        self, project_id: str, max_chars: int | None = None
    ) -> str:
        max_chars = (
            config.settings().notebook_read_max_chars
            if max_chars is None
            else max_chars
        )
        answer = await self._call("read", {})
        version = int(answer.get("version", 0))
        blocks = [render_page_cell(cell, version) for cell in answer.get("cells", [])]
        header = f"JupyterLab notebook: {answer.get('path', '(unsaved)')}; kernel {answer.get('kernel', 'unknown')}"
        return (
            header
            + "\n\n"
            + fit_notebook_context(
                blocks, NO_BINDINGS_NOTE, max_chars - len(header) - 2
            )
        )

    async def run_for_model(
        self, project_id: str, code: str
    ) -> str | NotebookRunOutcome:
        return render_page_run(await self._call("run", {"code": code}))

    async def edit_failed_cell_for_model(
        self, project_id: str, cell_id: str, source: str, version: int
    ) -> str | NotebookRunOutcome:
        if type(version) is not int:
            raise WorkspaceError(
                ErrorCode.STALE, "Notebook changed, read it again before correcting."
            )
        return render_page_run(
            await self._call(
                "edit", {"cell_id": cell_id, "source": source, "version": version}
            )
        )
