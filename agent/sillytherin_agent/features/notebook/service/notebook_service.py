"""Edit and run notebooks under a per-project lock, and build panel props."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Literal

from nbformat import NotebookNode

from sillytherin_agent import config
from sillytherin_agent.features.datasets.schemas import DatasetProps
from sillytherin_agent.features.notebook import repository as store
from sillytherin_agent.features.notebook import rules as notebook_rules
from sillytherin_agent.features.notebook.clients import KernelRegistry
from sillytherin_agent.features.notebook.models import RunResult
from sillytherin_agent.features.notebook.rules import Direction
from sillytherin_agent.features.notebook.schemas import (
    CellProps,
    CellStatus,
    CellType,
    NotebookProps,
    OutputProps,
)
from sillytherin_agent.features.projects import constants as project_constants
from sillytherin_agent.features.projects import service as project_service
from sillytherin_agent.features.projects.models import ProjectRef
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError

log = logging.getLogger(__name__)

from sillytherin_agent.features.notebook.service.model_context import (
    fit_notebook_context,
    render_model_cell,
    render_notebook_bindings,
    render_run_result,
)
from sillytherin_agent.features.notebook.service.outputs import (
    output_props,
    set_status,
    status_of,
    text_of,
)
from sillytherin_agent.features.notebook.service.recovery import (
    has_old_definition,
    require_correctable_cell,
)
from sillytherin_agent.features.notebook.service.runs import (
    NotebookRunOutcome,
    ProjectRunLocks,
)

PUSH_INTERVAL = 0.25  # seconds between live output pushes
Notify = Callable[[str, NotebookProps], Awaitable[None]]
DatasetState = Callable[
    [str], tuple[list[DatasetProps], int]
]  # project_id -> (datasets, datasets_rev)
RunBy = Literal[
    "assistant", "user"
]  # who started a run: notebook_run, or a cell run from the panel
AfterRun = Callable[
    [str, RunBy | None], None
]  # (project_id, by) -> scan its files/ for created datasets; called after every cell run


class NotebookService:
    """The only place that changes notebooks or runs code."""

    def __init__(
        self,
        kernels: KernelRegistry,
        root: Path | None = None,
        notify: Notify | None = None,
        datasets: DatasetState | None = None,
        after_run: AfterRun | None = None,
        *,
        run_locks: ProjectRunLocks | None = None,
    ) -> None:
        root = config.workspace_root(root)
        self.kernels = kernels
        self.root = root
        self.notify = notify
        self.datasets = datasets
        self.after_run = after_run
        self._edit_locks: dict[str, asyncio.Lock] = {}
        self._run_locks = run_locks or ProjectRunLocks()
        self._running: dict[str, str] = {}  # project_id -> running cell id
        self._queued: dict[str, list[str]] = {}  # project_id -> waiting cell ids
        self._live: dict[str, list[OutputProps]] = {}  # cell id -> outputs so far

    # ---- helpers ----

    def _edit_lock(self, pid: str) -> asyncio.Lock:
        return self._edit_locks.setdefault(pid, asyncio.Lock())

    def _run_lock(self, pid: str) -> asyncio.Lock:
        return self._run_locks.for_project(pid)

    def run_lock(self, project_id: str) -> asyncio.Lock:
        """The project's run lock, for CreatedDatasets.delete: no cell runs between its check and unlink."""
        return self._run_lock(project_id)

    def _props(
        self, pid: str, nb: NotebookNode, error: WorkspaceError | None = None
    ) -> NotebookProps:
        project = project_service.get_project(pid, self.root)
        datasets, datasets_rev = self.datasets(pid) if self.datasets else ([], 0)
        running = self._running.get(pid)
        queued = self._queued.get(pid, [])
        cells: list[CellProps] = []
        for cell in nb.cells:
            is_code = cell.cell_type == "code"
            status = (
                "running"
                if cell.id == running
                else "queued"
                if cell.id in queued
                else status_of(cell)
            )
            outputs = (
                self._live.get(cell.id)
                if cell.id == running
                else [output_props(o) for o in cell.get("outputs", [])]
            )
            cells.append(
                {
                    "id": cell.id,
                    "type": "code" if is_code else "markdown",
                    "source": text_of(cell.source),
                    "execution_count": cell.get("execution_count") if is_code else None,
                    "status": status if is_code else "idle",
                    "outputs": (outputs or []) if is_code else [],
                }
            )
        return {
            "project": {"id": project.id, "name": project.name},
            "version": notebook_rules.get_version(nb),
            "kernel": self.kernels.status(pid),
            "running_cell_id": running,
            "cells": cells,
            "error": {"code": error.code, "message": error.message} if error else None,
            "datasets": datasets,
            "datasets_rev": datasets_rev,
        }

    async def _push(self, pid: str, props: NotebookProps) -> None:
        if self.notify:
            await self.notify(pid, props)

    async def _change(
        self, pid: str, version: int | None, change: Callable[[NotebookNode], None]
    ) -> NotebookProps:
        """Load, check the version, apply `change`, bump, save, push."""
        async with self._edit_lock(pid):
            nb = store.load_notebook(pid, self.root)
            if version is not None and version != notebook_rules.get_version(nb):
                raise WorkspaceError(ErrorCode.STALE, "Notebook changed, reloaded.")
            change(nb)
            notebook_rules.bump_version(nb)
            store.save_notebook(pid, nb, self.root)
            props = self._props(pid, nb)
        await self._push(pid, props)
        return props

    # ---- reading ----

    async def props(
        self, project_id: str, error: WorkspaceError | None = None
    ) -> NotebookProps:
        """Current state of a project's notebook for the panel."""
        nb = store.load_notebook(project_id, self.root)
        return self._props(project_id, nb, error)

    # ---- editing (all check `version`) ----

    async def add_cell(
        self, project_id: str, version: int, after_id: str | None, cell_type: CellType
    ) -> NotebookProps:
        return await self._change(
            project_id,
            version,
            lambda nb: notebook_rules.add_cell(nb, cell_type, after_id),
        )

    async def update_cell(
        self, project_id: str, version: int, cell_id: str, source: str
    ) -> NotebookProps:
        return await self._change(
            project_id,
            version,
            lambda nb: notebook_rules.update_cell(nb, cell_id, source),
        )

    async def delete_cell(
        self, project_id: str, version: int, cell_id: str
    ) -> NotebookProps:
        return await self._change(
            project_id, version, lambda nb: notebook_rules.delete_cell(nb, cell_id)
        )

    async def move_cell(
        self, project_id: str, version: int, cell_id: str, direction: Direction
    ) -> NotebookProps:
        return await self._change(
            project_id,
            version,
            lambda nb: notebook_rules.move_cell(nb, cell_id, direction),
        )

    async def reorder_cell(
        self, project_id: str, version: int, cell_id: str, before_id: str | None
    ) -> NotebookProps:
        """Drag-and-drop: put `cell_id` just before `before_id` (None = at the end)."""
        return await self._change(
            project_id,
            version,
            lambda nb: notebook_rules.reorder_cell(nb, cell_id, before_id),
        )

    async def duplicate_cell(
        self, project_id: str, version: int, cell_id: str
    ) -> NotebookProps:
        return await self._change(
            project_id, version, lambda nb: notebook_rules.duplicate_cell(nb, cell_id)
        )

    async def clear_cell_outputs(
        self, project_id: str, version: int, cell_id: str
    ) -> NotebookProps:
        return await self._change(
            project_id,
            version,
            lambda nb: notebook_rules.clear_cell_outputs(nb, cell_id),
        )

    async def clear_outputs(self, project_id: str, version: int) -> NotebookProps:
        return await self._change(project_id, version, notebook_rules.clear_outputs)

    # ---- running ----

    async def run_cell(
        self, project_id: str, version: int, cell_id: str, source: str
    ) -> NotebookProps:
        """Save the source, run it, push outputs to every open panel of the project."""

        def save_source(nb: NotebookNode) -> None:
            cell = notebook_rules.find_cell(nb, cell_id)
            if cell.cell_type != "code":
                raise WorkspaceError(ErrorCode.NOT_CODE, "Notes don't run.")
            notebook_rules.update_cell(nb, cell_id, source)

        await self._change(project_id, version, save_source)
        await self._run(project_id, cell_id)
        return await self.props(project_id)

    async def _run(
        self,
        pid: str,
        cell_id: str,
        by: RunBy = "user",
        *,
        validated_source: str | None = None,
    ) -> RunResult | None:
        """Run one saved code cell; returns None if it vanished meanwhile. `by` goes to the created-file scan."""
        self._queued.setdefault(pid, []).append(cell_id)
        await self._push(pid, await self.props(pid))
        try:
            async with self._run_lock(pid):
                self._queued[pid].remove(cell_id)
                async with self._edit_lock(pid):
                    nb = store.load_notebook(pid, self.root)
                    try:
                        code = text_of(notebook_rules.find_cell(nb, cell_id).source)
                    except WorkspaceError:
                        return None
                    if validated_source is not None and code != validated_source:
                        raise WorkspaceError(
                            ErrorCode.STALE,
                            "The cell changed after validation; it was not run.",
                        )
                self._running[pid] = cell_id
                self._live[cell_id] = []
                await self._push(pid, await self.props(pid))

                last_push = [0.0]

                async def on_output(out: NotebookNode) -> None:
                    self._live[cell_id].append(output_props(out))
                    # At most a few pushes a second; the final state is pushed on save
                    now = time.monotonic()
                    if now - last_push[0] >= PUSH_INTERVAL:
                        last_push[0] = now
                        await self._push(pid, await self.props(pid))

                try:
                    files_dir = (
                        project_service.project_dir(pid, self.root)
                        / project_constants.FILES_DIR
                    )
                    result = await self.kernels.execute(pid, code, on_output, files_dir)
                except Exception:
                    # Tell every panel the run is over (e.g. Docker not running)
                    self._running.pop(pid, None)
                    self._live.pop(cell_id, None)
                    await self._push(pid, await self.props(pid))
                    raise
                finally:
                    self._running.pop(pid, None)
                    self._live.pop(cell_id, None)

                self._scan_created_datasets(
                    pid, by
                )  # before save_result's push, so that push shows the new card

                def save_result(nb: NotebookNode) -> None:
                    try:
                        cell = notebook_rules.find_cell(nb, cell_id)
                    except WorkspaceError:
                        return  # deleted while running: drop the result
                    cell.outputs = result.outputs
                    cell.execution_count = result.execution_count
                    set_status(cell, result.status)
                    if (
                        result.kernel_generation is not None
                        and text_of(cell.source) == code
                    ):
                        notebook_rules.record_kernel_generation(
                            cell, result.kernel_generation
                        )
                    else:
                        notebook_rules.clear_kernel_generation(cell)

                await self._change(pid, None, save_result)
                return result
        finally:
            if cell_id in self._queued.get(pid, []):
                self._queued[pid].remove(cell_id)

    def _scan_created_datasets(self, pid: str, by: RunBy | None = None) -> None:
        """Let the after-run hook list files the cell wrote; a scan problem never fails the run."""
        if self.after_run is None:
            return
        try:
            self.after_run(pid, by)
        except Exception:
            log.exception("Scanning %s for created datasets failed", pid)

    async def run_all(self, project_id: str, version: int) -> NotebookProps:
        """Run code cells top to bottom, skip notes, stop at the first error."""
        nb = store.load_notebook(project_id, self.root)
        if version != notebook_rules.get_version(nb):
            raise WorkspaceError(ErrorCode.STALE, "Notebook changed, reloaded.")
        for cell_id in [c.id for c in nb.cells if c.cell_type == "code"]:
            result = await self._run(project_id, cell_id)
            if result is not None and result.status != "done":
                break
        return await self.props(project_id)

    async def interrupt(self, project_id: str) -> NotebookProps:
        await self.kernels.interrupt(project_id)
        return await self.props(project_id)

    async def restart(self, project_id: str) -> NotebookProps:
        """Fresh kernel: variables cleared, cells and outputs kept."""
        await self.kernels.restart(
            project_id,
            project_service.project_dir(project_id, self.root)
            / project_constants.FILES_DIR,
        )
        props = await self.props(project_id)
        await self._push(project_id, props)
        return props

    # ---- projects (bar under the message box) ----

    async def list_projects(self) -> list[ProjectRef]:
        return [
            {"id": p.id, "name": p.name}
            for p in project_service.list_projects(self.root)
        ]

    async def create_project(self, name: str) -> NotebookProps:
        project = project_service.create_project(name, self.root)
        return await self.props(project.id)

    # ---- model tools ----

    async def read_for_model(
        self, project_id: str, max_chars: int | None = None
    ) -> str:
        """Cells, trimmed outputs and variable names as text (notebook_read)."""
        max_chars = (
            config.settings().notebook_read_max_chars
            if max_chars is None
            else max_chars
        )
        notebook = store.load_notebook(project_id, self.root)
        generation = self.kernels.generation(project_id)
        bindings = (
            await self.kernels.notebook_bindings(project_id)
            if self.kernels.status(project_id) == "idle"
            else None
        )
        if generation != self.kernels.generation(project_id):
            bindings = None
            generation = None
        statuses: dict[str, CellStatus] = dict.fromkeys(
            self._queued.get(project_id, []), "queued"
        )
        if running_cell_id := self._running.get(project_id):
            statuses[running_cell_id] = "running"
        version = notebook_rules.get_version(notebook)
        blocks = [
            render_model_cell(
                cell, generation, version, statuses.get(cell.id, status_of(cell))
            )
            for cell in notebook.cells
        ]
        footer = render_notebook_bindings(bindings, max_chars)
        return fit_notebook_context(blocks, footer, max_chars)

    async def diagnose_failed_cell(
        self, project_id: str, cell_id: str, result: RunResult
    ) -> NotebookRunOutcome | None:
        generation = result.kernel_generation
        name = result.missing_name
        if result.status != "error" or not generation or not name:
            return None
        if self.kernels.generation(project_id) != generation:
            return None
        bindings = await self.kernels.notebook_bindings(project_id)
        if (
            bindings is None
            or bindings.truncated
            or name in bindings.modules
            or name in bindings.variables
        ):
            return None
        if self.kernels.generation(project_id) != generation:
            return None
        notebook = store.load_notebook(project_id, self.root)
        if has_old_definition(notebook, cell_id, generation, name):
            return NotebookRunOutcome.RESTART_REQUIRED
        return None

    async def edit_failed_cell_for_model(
        self, project_id: str, cell_id: str, source: str, version: int
    ) -> str | NotebookRunOutcome:
        async with self._edit_lock(project_id):
            notebook = store.load_notebook(project_id, self.root)
            if type(version) is not int or version != notebook_rules.get_version(
                notebook
            ):
                raise WorkspaceError(
                    ErrorCode.STALE,
                    "Notebook changed, read it again before correcting.",
                )
            require_correctable_cell(notebook, cell_id, source)
        files_dir = (
            project_service.project_dir(project_id, self.root)
            / project_constants.FILES_DIR
        )
        await self.kernels.validate_cell_source(project_id, files_dir, source)

        def replace_source(notebook: NotebookNode) -> None:
            require_correctable_cell(notebook, cell_id, source)
            notebook_rules.update_cell(notebook, cell_id, source)

        await self._change(project_id, version, replace_source)
        return await self.run_model_cell(project_id, cell_id, source)

    async def run_for_model(
        self, project_id: str, code: str
    ) -> str | NotebookRunOutcome:
        """Add a code cell at the end, run it, return trimmed output text (notebook_run)."""
        files_dir = (
            project_service.project_dir(project_id, self.root)
            / project_constants.FILES_DIR
        )
        await self.kernels.validate_cell_source(project_id, files_dir, code)
        added: dict[str, str] = {}

        def add(nb: NotebookNode) -> None:
            cell = notebook_rules.add_cell(nb, "code", None)
            notebook_rules.update_cell(nb, cell.id, code)
            notebook_rules.mark_assistant_cell(cell)
            added["id"] = cell.id

        await self._change(project_id, None, add)
        return await self.run_model_cell(project_id, added["id"], code)

    async def run_model_cell(
        self, project_id: str, cell_id: str, source: str
    ) -> str | NotebookRunOutcome:
        result = await self._run(
            project_id, cell_id, by="assistant", validated_source=source
        )
        if result is None:
            return "The cell was deleted before it ran."
        outcome = await self.diagnose_failed_cell(project_id, cell_id, result)
        if outcome is not None:
            return outcome
        notebook = store.load_notebook(project_id, self.root)
        return render_run_result(result, cell_id, notebook_rules.get_version(notebook))
