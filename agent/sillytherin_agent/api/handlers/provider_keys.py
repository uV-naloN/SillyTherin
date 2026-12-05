"""Handle the Providers section of Settings: list, save and remove keys."""

import logging

from pydantic import ValidationError

from sillytherin_agent.api.frames import PanelAction
from sillytherin_agent.api.sessions import OpenChat
from sillytherin_agent.features.provider_keys.constants import (
    LIST_ACTION,
    REMOVE_ACTION,
    SAVE_ACTION,
)
from sillytherin_agent.features.provider_keys.exceptions import KeyProblem
from sillytherin_agent.features.provider_keys.models import ProviderKeyRow
from sillytherin_agent.features.provider_keys.schemas import (
    KeyActionResult,
    KeyRejected,
    RemoveKeyPayload,
    SaveKeyPayload,
)

log = logging.getLogger(__name__)
GENERIC_FAILURE = "Something went wrong; see the app log."


def rows_for_page(rows: list[ProviderKeyRow]) -> list[dict]:
    return [{"provider": row.provider, "masked": row.masked} for row in rows]


def reject(code: str, message: str) -> KeyRejected:
    return {"state": "error", "error": {"code": code, "message": message}}


def failed() -> KeyRejected:
    """The answer when a key action crashed; the key is in no part of it."""
    return reject("INTERNAL", GENERIC_FAILURE)


async def refresh_model_lists(chat: OpenChat, provider: str) -> None:
    """A key changed: forget that provider's model list and re-send the Model list to every open chat.

    A search-only provider (Exa, SerpApi) has no models, so its key changes nothing here."""
    llm = chat.panel_actions.llm_provider
    if llm is None or provider not in llm.model_providers():
        return
    llm.invalidate(provider)
    await chat.panel_actions.chats.refresh_pickers()


async def on_list_keys(chat: OpenChat, _event: PanelAction) -> KeyActionResult:
    """The five rows; masks only."""
    return {"providers": rows_for_page(chat.panel_actions.provider_keys.statuses())}  # type: ignore[typeddict-item]


async def on_save_key(chat: OpenChat, event: PanelAction) -> KeyActionResult:
    """Save or replace one key. Never log, echo or answer with the pasted text."""
    try:
        payload = SaveKeyPayload.model_validate(event.payload)
    except ValidationError:
        return reject("BAD_PAYLOAD", "Invalid key.")
    try:
        rows = await chat.panel_actions.provider_keys.save(
            payload.provider, payload.key.get_secret_value()
        )
    except KeyProblem as problem:
        return reject(problem.code, problem.message)
    await refresh_model_lists(chat, payload.provider)
    return {"state": "saved", "providers": rows_for_page(rows)}  # type: ignore[typeddict-item]


async def on_remove_key(chat: OpenChat, event: PanelAction) -> KeyActionResult:
    """Remove one saved key."""
    try:
        payload = RemoveKeyPayload.model_validate(event.payload)
    except ValidationError:
        return reject("BAD_PAYLOAD", "Invalid key.")
    try:
        rows = await chat.panel_actions.provider_keys.remove(payload.provider)
    except KeyProblem as problem:
        return reject(problem.code, problem.message)
    await refresh_model_lists(chat, payload.provider)
    return {"state": "removed", "providers": rows_for_page(rows)}  # type: ignore[typeddict-item]


# Panel actions answered over the chat socket itself: (chat, event) -> result
PANEL_ACTIONS = {
    LIST_ACTION: on_list_keys,
    SAVE_ACTION: on_save_key,
    REMOVE_ACTION: on_remove_key,
}
