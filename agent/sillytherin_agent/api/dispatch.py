"""Dispatch browser actions against the project bound to the chat."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from sillytherin_agent.agent.context import current_chat
from sillytherin_agent.agent.ports import ChatState
from sillytherin_agent.api.frames import PanelAction, parse_page_event
from sillytherin_agent.api.handlers import datasets as dataset_handlers
from sillytherin_agent.api.handlers import notebook as notebook_handlers
from sillytherin_agent.api.handlers import projects as project_handlers
from sillytherin_agent.api.handlers import provider_keys as provider_key_handlers
from sillytherin_agent.api.handlers import web_search as web_search_handlers
from sillytherin_agent.api.handlers.chat import PAGE_EVENT_HANDLERS, EventHandler
from sillytherin_agent.api.pushes import (
    ChatRegistry,
    PanelRegistry,
    SessionWorkspaceLink,
    skip_session,
)
from sillytherin_agent.api.session_frames import PanelResult
from sillytherin_agent.api.sessions import OpenChat, refuse
from sillytherin_agent.features.datasets.service.downloads import DatasetService
from sillytherin_agent.features.kaggle.rules import reject_import
from sillytherin_agent.features.kaggle.service import (
    KaggleAccountService,
    OpenBrowser,
)
from sillytherin_agent.features.llm_provider.service import LlmProviderService
from sillytherin_agent.features.notebook.schemas import NotebookProps
from sillytherin_agent.features.notebook.service import NotebookService
from sillytherin_agent.features.projects.service import session_project
from sillytherin_agent.features.provider_keys.service import ProviderKeyService
from sillytherin_agent.features.web.service import SearchService
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError
from sillytherin_agent.shared.ui import ToastKind
from sillytherin_agent.shared.wire import EventError, PageEvent

if TYPE_CHECKING:  # the objects are built in bootstrap and only passed through here
    from sillytherin_agent.features.datasets.clients.kaggle import (
        KaggleDatasetDownloads,
    )
    from sillytherin_agent.features.datasets.tools.describe import ChatLooks
    from sillytherin_agent.features.kaggle.clients.my_datasets import MyKaggleDatasets

log = logging.getLogger(__name__)
GENERIC_FAILURE = "Something went wrong; see the app log."
SendToast = Callable[[str, ToastKind], Awaitable[None]]
ActionPayload = dict[str, Any]
ActionResult = dict[str, Any]


# Allowed payload fields per action: name -> type. Unknown fields are ignored.
FIELDS: dict[str, dict[str, type | tuple[type, ...]]] = {
    "nb_add_cell": {"version": int, "after_id": (str, type(None)), "type": str},
    "nb_update_cell": {"version": int, "cell_id": str, "source": str},
    "nb_delete_cell": {"version": int, "cell_id": str},
    "nb_move_cell": {"version": int, "cell_id": str, "direction": str},
    "nb_reorder_cell": {"version": int, "cell_id": str, "before_id": (str, type(None))},
    "nb_duplicate_cell": {"version": int, "cell_id": str},
    "nb_clear_cell_outputs": {"version": int, "cell_id": str},
    "nb_run_cell": {"version": int, "cell_id": str, "source": str},
    "nb_run_all": {"version": int},
    "nb_interrupt": {"version": int},
    "nb_restart": {"version": int},
    "nb_clear_outputs": {"version": int},
    "nb_list_projects": {},
    "nb_switch_project": {"project_id": str},
    "nb_create_project": {"name": str},
    "ds_delete": {"dataset_id": str},  # confirmed in the panel first
    "ds_cancel": {"dataset_id": str},  # stop a running or queued download
    "kg_list_my_datasets": {},  # no fields: whose datasets is never the page's choice
}
OPTIONAL = {
    ("nb_add_cell", "after_id"),
    ("nb_add_cell", "type"),
    ("nb_reorder_cell", "before_id"),
}


def read_payload(name: str, payload: object) -> ActionPayload:
    """Check the payload against FIELDS[name]; BAD_PAYLOAD if wrong. Extra fields are dropped."""
    fields = FIELDS.get(name)
    if fields is None or not isinstance(payload, dict):
        raise WorkspaceError(ErrorCode.BAD_PAYLOAD, "Bad request.")
    clean: ActionPayload = {}
    for key, kind in fields.items():
        if key not in payload:
            if (name, key) in OPTIONAL:
                continue
            raise WorkspaceError(ErrorCode.BAD_PAYLOAD, f"Missing {key}.")
        value = payload[key]
        # bool is a subclass of int; don't accept True as a version
        if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
            raise WorkspaceError(ErrorCode.BAD_PAYLOAD, f"Bad {key}.")
        clean[key] = value
    return clean


class PanelActions:
    """Coordinate the workspace actions, its panel subscriptions, and the Kaggle controls."""

    def __init__(
        self,
        notebook: NotebookService,
        datasets: DatasetService,
        panels: PanelRegistry,
        chats: ChatRegistry,
        looked: ChatLooks,
        kaggle_account: KaggleAccountService,
        my_kaggle_datasets: MyKaggleDatasets,
        kaggle_downloads: KaggleDatasetDownloads,
        open_browser: OpenBrowser,
        provider_keys: ProviderKeyService,
        search: SearchService,
        llm_provider: LlmProviderService | None = None,
    ) -> None:
        self.notebook = notebook
        self.datasets = datasets
        self.panels = panels
        self.chats = chats
        self.looked = looked
        self.kaggle_account = kaggle_account
        self.my_kaggle_datasets = my_kaggle_datasets
        self.kaggle_downloads = kaggle_downloads
        self.open_browser = open_browser
        self.provider_keys = provider_keys
        self.search = search
        self.llm_provider = llm_provider
        self._dataset_actions = dataset_handlers.project_dataset_actions(datasets)

    def project_for(self, session: ChatState) -> str:
        return session_project(session, self.notebook.root)

    async def dispatch(
        self, session: ChatState, name: str, payload: object
    ) -> ActionResult:
        """Validate the action, then resolve its project from the chat."""
        clean_payload = read_payload(name, payload)
        if name == "kg_list_my_datasets":
            return (await self.my_kaggle_datasets.list_owned()).to_page()
        if name == "nb_list_projects":
            return {
                "projects": await self.notebook.list_projects(),
                "current": self.project_for(session),
            }
        session_action = project_handlers.PANEL_ACTIONS.get(name)
        if session_action is not None:
            return dict(await session_action(self.notebook, session, clean_payload))

        project_id = self.project_for(session)
        dataset_action = self._dataset_actions.get(name)
        if dataset_action is not None:
            await dataset_action(project_id, clean_payload["dataset_id"])
            return dict(await self.notebook.props(project_id))
        return dict(
            await notebook_handlers.PANEL_ACTIONS[name](
                self.notebook, project_id, clean_payload
            )
        )

    async def handle(
        self, session: ChatState, name: str, payload: object
    ) -> ActionResult:
        """On rejection, send the latest panel props with the error banner."""
        try:
            return await self.dispatch(session, name, payload)
        except WorkspaceError as error:
            try:
                return dict(await self.notebook.props(self.project_for(session), error))
            except WorkspaceError:
                return {"error": {"code": error.code, "message": error.message}}
        except Exception:
            log.exception("Notebook action %s failed", name)
            error = WorkspaceError("INTERNAL", "Something went wrong; see the app log.")
            return dict(await self.notebook.props(self.project_for(session), error))

    async def run_panel_action(
        self, workspace_binding: SessionWorkspaceLink, name: str, payload: object
    ) -> ActionResult:
        """Apply an action and update the panel subscription when the project changes."""
        session = workspace_binding.state
        token = (
            skip_session.set(session.session_id)
            if name in notebook_handlers.EDIT_ACTIONS
            else None
        )
        try:
            result = await self.handle(session, name, payload)
        finally:
            if token is not None:
                skip_session.reset(token)
        if (
            project_handlers.moved_to_another_project(name, result)
            and self.project_for(session) == result["project"]["id"]
        ):
            self.panels.open(
                result["project"]["id"], session.session_id, workspace_binding.panel
            )
            if name == "nb_switch_project":
                await dataset_handlers.toast_missing_created_files(
                    self.datasets,
                    result["project"]["id"],
                    workspace_binding.toaster.show_toast,
                )
        return result

    async def open_chat(self, workspace_binding: SessionWorkspaceLink) -> NotebookProps:
        """Register an opened chat and return its current panel props."""
        session = workspace_binding.state
        project_id = self.project_for(session)
        dataset_handlers.list_created_datasets_now(self.datasets, project_id)
        props = await self.notebook.props(project_id)
        self.panels.open(project_id, session.session_id, workspace_binding.panel)
        self.chats.register(workspace_binding)
        await dataset_handlers.toast_missing_created_files(
            self.datasets, project_id, workspace_binding.toaster.show_toast
        )
        return props

    def close_chat(self, session_id: str) -> None:
        self.panels.unregister(session_id)
        self.chats.unregister(session_id)
        self.datasets.drop_notes(session_id)
        self.looked.forget(session_id)


async def handle_frame(chat: OpenChat, frame: str) -> None:
    try:
        event = parse_page_event(frame)
    except ValueError:
        await refuse(chat, EventError.BAD_EVENT, "Not a valid event.")
        return
    try:
        await EVENT_HANDLERS[type(event)](chat, event)
    except Exception:
        log.exception("Handling %s failed", type(event).__name__)
        await refuse(chat, EventError.INTERNAL, GENERIC_FAILURE)


async def run_workspace_panel_action(chat: OpenChat, event: PanelAction) -> dict:
    return await chat.panel_actions.run_panel_action(
        chat.workspace_binding, event.name, event.payload
    )


async def on_panel_action(chat: OpenChat, event: PanelAction) -> None:
    """Panel actions run beside the chat (a cell may run for a while) and answer this tab when done."""

    async def run_action() -> None:
        current_chat.set(chat.context)
        try:
            result = await ANSWERED_HERE.get(event.name, run_workspace_panel_action)(
                chat, event
            )
        except Exception as error:
            if event.name in provider_key_handlers.PANEL_ACTIONS:
                log.warning(
                    "Provider key action failed (%s)", type(error).__name__
                )  # no traceback: it could quote the key
                result = provider_key_handlers.failed()
            elif event.name in web_search_handlers.PANEL_ACTIONS:
                log.warning(
                    "Search provider action failed (%s)", type(error).__name__
                )  # no traceback
                result = web_search_handlers.failed()
            elif event.name in dataset_handlers.PANEL_ACTIONS:
                log.warning("Kaggle panel action failed (%s)", type(error).__name__)
                result = reject_import("INTERNAL", GENERIC_FAILURE)
            else:
                log.exception("Panel action %s failed", event.name)
                await refuse(chat, EventError.INTERNAL, GENERIC_FAILURE)
                return
        await chat.outbox.send(PanelResult(request_id=event.request_id, result=result))

    task = asyncio.create_task(run_action())
    chat.tasks.add(task)
    task.add_done_callback(chat.tasks.discard)
    if event.name in dataset_handlers.PANEL_ACTIONS:
        chat.kaggle.tasks.add(task)
        task.add_done_callback(chat.kaggle.tasks.discard)


# Panel actions answered on the chat socket itself (Kaggle's picker and the provider keys), not by the notebook
ANSWERED_HERE = {
    **dataset_handlers.PANEL_ACTIONS,
    **provider_key_handlers.PANEL_ACTIONS,
    **web_search_handlers.PANEL_ACTIONS,
}

# Chat events come from handlers/chat.py; the panel action is routed here
EVENT_HANDLERS: dict[type[PageEvent], EventHandler] = {
    **PAGE_EVENT_HANDLERS,
    PanelAction: on_panel_action,
}
