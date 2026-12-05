"""The app operations a notebook tool needs during one chat turn."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Protocol

from sillytherin_agent.features.notebook.service import NotebookRunOutcome

ApproveRun = Callable[[str, list[str]], Awaitable[bool]]  # (code, risk reasons) -> Run?


class NotebookReader(Protocol):
    async def read_for_model(self, project_id: str) -> str: ...


class NotebookRunner(Protocol):
    async def run_for_model(
        self, project_id: str, code: str
    ) -> str | NotebookRunOutcome: ...


class NotebookEditor(Protocol):
    async def edit_failed_cell_for_model(
        self,
        project_id: str,
        cell_id: str,
        source: str,
        version: int,
    ) -> str | NotebookRunOutcome: ...


class NotebookAccess(NotebookReader, NotebookRunner, NotebookEditor, Protocol):
    """The notebook operations used by the agent."""


class DatasetDescriptions(Protocol):
    def needs_description(self, project_id: str) -> Sequence[Mapping[str, Any]]: ...


class DatasetLooks(Protocol):
    def remember(self, session_id: str, project_id: str, dataset_id: str) -> None: ...


class NotebookToolContext(Protocol):
    notebook: NotebookAccess
    datasets: DatasetDescriptions
    project_id: str
    session_id: str
    approve_run: ApproveRun
    approve_every_run: bool  # the notebook is the user's own: ask before every run
    looked: DatasetLooks
