"""Handle the Kaggle dataset picker and project dataset actions."""

import logging
from collections.abc import Awaitable, Callable
from functools import partial
from typing import TYPE_CHECKING

from pydantic import ValidationError

from sillytherin_agent.api.frames import PanelAction
from sillytherin_agent.api.pushes import SessionWorkspaceLink
from sillytherin_agent.api.sessions import KaggleSocketSelections, OpenChat
from sillytherin_agent.features.datasets.constants import (
    DOWNLOAD_ACTION,
    MAX_PENDING_IMPORTS,
    RECONNECT,
)
from sillytherin_agent.features.datasets.service.created_files import missing_notice
from sillytherin_agent.features.datasets.service.downloads import DatasetService
from sillytherin_agent.features.kaggle.models import (
    ApproveKaggleImport,
    KaggleImportError,
    KaggleImportSelection,
)
from sillytherin_agent.features.kaggle.rules import reject_import
from sillytherin_agent.features.kaggle.schemas import (
    KaggleDownloadPayload,
    KaggleDownloadResult,
)
from sillytherin_agent.features.kaggle.service import (
    KAGGLE_SWITCH_ID,
    ChatSide,
    account_change,
    apply_account_change,
)
from sillytherin_agent.features.projects.service import project_generation
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError
from sillytherin_agent.shared.ui import ToastKind

if TYPE_CHECKING:
    from sillytherin_agent.api.dispatch import PanelActions

log = logging.getLogger(__name__)
SendToast = Callable[[str, ToastKind], Awaitable[None]]


async def on_list_kaggle_datasets(chat: OpenChat, _event: PanelAction) -> dict:
    kaggle_selections = chat.kaggle
    kaggle_selections.listing_generation += 1
    list_generation = kaggle_selections.listing_generation
    kaggle_selections.owned_refs = frozenset()
    account_generation = chat.panel_actions.kaggle_account.connection_generation
    answer = await chat.panel_actions.my_kaggle_datasets.list_owned()
    if (
        kaggle_selections.listing_generation != list_generation
        or account_generation != chat.panel_actions.kaggle_account.connection_generation
    ):
        return {
            "state": "signed_out",
            "username": None,
            "datasets": [],
            "is_truncated": False,
        }
    if answer.state == "listed":
        kaggle_selections.account_generation = account_generation
        kaggle_selections.owned_refs = frozenset(
            row.ref.lower() for row in answer.datasets
        )
    return answer.to_page()


async def on_kaggle_download(
    chat: OpenChat, event: PanelAction
) -> KaggleDownloadResult:
    try:
        payload = KaggleDownloadPayload.model_validate(event.payload)
    except ValidationError:
        return reject_import(ErrorCode.BAD_PAYLOAD, "Invalid Kaggle dataset selection.")
    kaggle_selections = chat.kaggle
    project = chat.panel_actions.project_for(chat.state)
    account = chat.panel_actions.kaggle_account
    if payload.project_id != project:
        return reject_import(
            KaggleImportError.STALE_PROJECT,
            "Switch back to the target project and try again.",
        )
    if (
        account.status().state != "connected"
        or kaggle_selections.account_generation
        not in (-1, account.connection_generation)
    ):
        return reject_import(ErrorCode.KAGGLE_SIGNIN, RECONNECT)
    ref = payload.ref.lower()
    if ref not in kaggle_selections.owned_refs:
        return reject_import(
            ErrorCode.NOT_FOUND, "Dataset not in your current Kaggle list."
        )
    selection = KaggleImportSelection(
        project, project_generation(chat.state), account.connection_generation, ref
    )
    if (
        selection in kaggle_selections.pending
        or len(kaggle_selections.pending) >= MAX_PENDING_IMPORTS
    ):
        return reject_import(
            ErrorCode.BUSY,
            "A Kaggle download is already being prepared. Try again shortly.",
        )
    return await start_kaggle_selection(
        chat, kaggle_selections, selection, event.request_id
    )


async def start_kaggle_selection(
    chat: OpenChat,
    kaggle_selections: KaggleSocketSelections,
    selection: KaggleImportSelection,
    request_id: str,
) -> KaggleDownloadResult:
    def is_current() -> bool:
        return (
            chat.kaggle is kaggle_selections
            and project_generation(chat.state) == selection.project_generation
            and chat.panel_actions.kaggle_account.connection_generation
            == selection.account_generation
            and selection.ref in kaggle_selections.owned_refs
        )

    kaggle_selections.pending.add(selection)
    try:
        return await download_picked_kaggle_dataset(
            chat.panel_actions,
            selection,
            approve=partial(chat.asker.ask_kaggle_download, request_id),
            is_selection_current=is_current,
        )
    finally:
        kaggle_selections.pending.discard(selection)


# Panel actions answered over the chat socket itself: (chat, event) -> result
PANEL_ACTIONS = {
    DOWNLOAD_ACTION: on_kaggle_download,
    "kg_list_my_datasets": on_list_kaggle_datasets,
}


def project_dataset_actions(
    datasets: DatasetService,
) -> dict[str, Callable[[str, str], Awaitable[None]]]:
    """Panel actions on one project dataset: (project_id, dataset_id) -> nothing; the panel then gets fresh props."""
    return {"ds_delete": datasets.delete, "ds_cancel": datasets.cancel}


async def toast_missing_created_files(
    dataset_service: DatasetService, project_id: str, send_toast: SendToast
) -> None:
    """One warning toast naming the project's created files that can't be found.

    Called once when a chat opens a workspace (start or switch), so it shows once per opening.
    """
    missing_names = dataset_service.created.missing_names(project_id)
    if missing_names:
        await send_toast(missing_notice(missing_names), "warning")


def list_created_datasets_now(dataset_service: DatasetService, project_id: str) -> None:
    """Scan once on opening, so files made before this feature existed show without running a cell."""
    try:
        dataset_service.sync_created(project_id)
    except Exception:
        log.exception("Scanning %s for created datasets failed", project_id)


async def apply_kaggle_switch(
    panel_actions: "PanelActions",
    previous_settings: dict[str, bool],
    new_settings: dict[str, bool],
    workspace_binding: SessionWorkspaceLink,
) -> None:
    change = account_change(
        bool(previous_settings.get(KAGGLE_SWITCH_ID)),
        bool(new_settings.get(KAGGLE_SWITCH_ID)),
    )
    if change is None:
        return

    async def resend() -> None:
        await panel_actions.chats.resend_settings(
            workspace_binding, panel_actions.kaggle_account.status()
        )

    chat = ChatSide(
        open_browser=panel_actions.open_browser,
        popup=workspace_binding.popup,
        send_toast=workspace_binding.toaster.show_toast,
        resend_settings=resend,
    )
    await apply_account_change(change, panel_actions.kaggle_account, chat)


async def download_picked_kaggle_dataset(
    panel_actions: "PanelActions",
    selection: KaggleImportSelection,
    *,
    approve: ApproveKaggleImport,
    is_selection_current: Callable[[], bool],
) -> KaggleDownloadResult:
    try:
        return await panel_actions.datasets.request_kaggle_import(
            selection,
            panel_actions.kaggle_downloads,
            approve=approve,
            is_selection_current=is_selection_current,
        )
    except WorkspaceError as error:
        if error.code == ErrorCode.KAGGLE_SIGNIN:
            await panel_actions.kaggle_account.forget_if_generation(
                selection.account_generation
            )
        return reject_import(error.code, error.message)
