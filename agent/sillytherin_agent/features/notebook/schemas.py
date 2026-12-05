"""Notebook panel payloads and status values."""

from typing import Literal, TypedDict

from sillytherin_agent.features.datasets.schemas import DatasetProps
from sillytherin_agent.features.projects.models import ProjectRef

CellType = Literal["code", "markdown"]

KernelStatus = Literal["off", "starting", "idle", "busy", "dead", "unavailable"]


CellStatus = Literal[
    "idle", "queued", "running", "done", "error", "interrupted", "timeout"
]

OutputKind = Literal["stdout", "stderr", "result", "image", "error"]


class OutputProps(TypedDict):
    kind: OutputKind  # how to render it
    text: str  # stdout/stderr/result text, or a traceback
    image: str  # base64 PNG for kind == "image"


class CellProps(TypedDict):
    id: str  # stable nbformat id, survives reordering
    type: CellType  # code runs in the kernel; markdown is a note, never run
    source: str  # the code, or the note's Markdown (<= 100 KB)
    execution_count: int | None  # the [n] label; always None for notes
    status: CellStatus  # the cell's badge
    outputs: list[OutputProps]  # what to show under the cell; empty for notes


class ErrorProps(TypedDict):
    code: str  # an ErrorCode value
    message: str  # one-line banner text


class NotebookProps(TypedDict):
    project: ProjectRef
    version: int  # sent back with edits so stale ones are rejected
    kernel: KernelStatus  # status dot; enables Stop / Restart
    running_cell_id: str | None  # which cell shows the spinner
    cells: list[CellProps]
    error: ErrorProps | None  # set when the action was rejected
    datasets: list[DatasetProps]  # the project's datasets
    datasets_rev: (
        int  # bumps on every dataset change, so the panel keeps the newest list
    )
