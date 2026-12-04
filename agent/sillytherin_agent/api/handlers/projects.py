"""Handle project selection and creation from the browser."""

from collections.abc import Awaitable, Callable
from typing import Any

from sillytherin_agent.agent.ports import ChatState
from sillytherin_agent.features.notebook.schemas import NotebookProps
from sillytherin_agent.features.notebook.service import NotebookService
from sillytherin_agent.features.projects import service as project_service
from sillytherin_agent.features.projects.service import set_active_project
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError

ActionPayload = dict[str, Any]


async def switch_project(
    notebook: NotebookService, session: ChatState, project_id: str
) -> NotebookProps:
    """Point this chat at an existing project (the only way to change it)."""
    if project_id not in {
        project.id for project in project_service.list_projects(notebook.root)
    }:
        raise WorkspaceError(ErrorCode.NOT_FOUND, "Unknown project.")
    set_active_project(session, project_id)
    return await notebook.props(project_id)


async def create_and_switch(
    notebook: NotebookService, session: ChatState, name: str
) -> NotebookProps:
    props = await notebook.create_project(name)
    set_active_project(session, props["project"]["id"])
    return props


# Actions that change which project the chat points at: they get the session, not a project id.
PANEL_ACTIONS: dict[
    str, Callable[[NotebookService, ChatState, ActionPayload], Awaitable[NotebookProps]]
] = {
    "nb_switch_project": lambda notebook, session, payload: switch_project(
        notebook, session, payload["project_id"]
    ),
    "nb_create_project": lambda notebook, session, payload: create_and_switch(
        notebook, session, payload["name"]
    ),
}


def moved_to_another_project(name: str, result: dict[str, Any]) -> bool:
    is_project_change = name in ("nb_switch_project", "nb_create_project")
    return is_project_change and "project" in result and not result.get("error")
