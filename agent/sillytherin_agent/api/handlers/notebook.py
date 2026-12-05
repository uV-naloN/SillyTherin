"""Map notebook panel actions to notebook service methods."""

from collections.abc import Awaitable, Callable
from typing import Any

from sillytherin_agent.features.notebook.schemas import NotebookProps
from sillytherin_agent.features.notebook.service import NotebookService

ActionPayload = dict[str, Any]


# Actions on the chat's current project: (service, project_id, payload) -> props.
PANEL_ACTIONS: dict[
    str, Callable[[NotebookService, str, ActionPayload], Awaitable[NotebookProps]]
] = {
    "nb_add_cell": lambda notebook, project_id, payload: notebook.add_cell(
        project_id,
        payload["version"],
        payload.get("after_id"),
        payload.get("type", "code"),
    ),
    "nb_update_cell": lambda notebook, project_id, payload: notebook.update_cell(
        project_id, payload["version"], payload["cell_id"], payload["source"]
    ),
    "nb_delete_cell": lambda notebook, project_id, payload: notebook.delete_cell(
        project_id, payload["version"], payload["cell_id"]
    ),
    "nb_move_cell": lambda notebook, project_id, payload: notebook.move_cell(
        project_id, payload["version"], payload["cell_id"], payload["direction"]
    ),
    "nb_reorder_cell": lambda notebook, project_id, payload: notebook.reorder_cell(
        project_id, payload["version"], payload["cell_id"], payload.get("before_id")
    ),
    "nb_duplicate_cell": lambda notebook, project_id, payload: notebook.duplicate_cell(
        project_id, payload["version"], payload["cell_id"]
    ),
    "nb_clear_cell_outputs": lambda notebook, project_id, payload: (
        notebook.clear_cell_outputs(project_id, payload["version"], payload["cell_id"])
    ),
    "nb_run_cell": lambda notebook, project_id, payload: notebook.run_cell(
        project_id, payload["version"], payload["cell_id"], payload["source"]
    ),
    "nb_run_all": lambda notebook, project_id, payload: notebook.run_all(
        project_id, payload["version"]
    ),
    "nb_interrupt": lambda notebook, project_id, _payload: notebook.interrupt(
        project_id
    ),
    "nb_restart": lambda notebook, project_id, _payload: notebook.restart(project_id),
    "nb_clear_outputs": lambda notebook, project_id, payload: notebook.clear_outputs(
        project_id, payload["version"]
    ),
}

EDIT_ACTIONS = {
    "nb_add_cell",
    "nb_update_cell",
    "nb_delete_cell",
    "nb_move_cell",
    "nb_reorder_cell",
    "nb_duplicate_cell",
    "nb_clear_cell_outputs",
    "nb_clear_outputs",
}
