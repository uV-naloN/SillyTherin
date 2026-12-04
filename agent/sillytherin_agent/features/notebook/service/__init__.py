"""Edit and run notebooks under a per-project lock, and build panel props.

One file per topic: `notebook_service` (the entry point), `outputs`, `model_context`, `recovery`, `runs`.
"""

from sillytherin_agent.features.notebook.service.notebook_service import NotebookService
from sillytherin_agent.features.notebook.service.outputs import output_props
from sillytherin_agent.features.notebook.service.runs import (
    NotebookRunOutcome,
    ProjectRunLocks,
)

__all__ = ["NotebookRunOutcome", "NotebookService", "ProjectRunLocks", "output_props"]
