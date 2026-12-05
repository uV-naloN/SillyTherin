"""The workspace operations and per-turn facts a workspace tool needs during one chat turn."""

from typing import Protocol

from sillytherin_agent.features.workspace.models import WorkspaceListing


class WorkspaceLister(Protocol):
    def list_folder(
        self, project_id: str, path: str = "", pattern: str = ""
    ) -> WorkspaceListing: ...


class WorkspaceToolContext(Protocol):
    """What a workspace tool reads from the running message; never shown to the model."""

    workspace: WorkspaceLister
    project_id: str  # the chat's project; the model can never choose it


def resolve_workspace(
    context: WorkspaceToolContext, bound: WorkspaceLister | None
) -> WorkspaceLister:
    """The workspace service bound to the tool at startup, or the one the message carries."""
    return bound if bound is not None else context.workspace
