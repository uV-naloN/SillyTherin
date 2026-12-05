"""Handle the Web search provider menu in Settings → Tools."""

from pydantic import ValidationError

from sillytherin_agent.api.frames import PanelAction
from sillytherin_agent.api.sessions import OpenChat
from sillytherin_agent.features.web.constants import LOAD_ACTION, SET_ACTION
from sillytherin_agent.features.web.exceptions import SearchProblem
from sillytherin_agent.features.web.schemas import (
    SearchProviderRejected,
    SearchProviderResult,
    SetSearchProviderPayload,
)

GENERIC_FAILURE = "Something went wrong; see the app log."


def reject(code: str, message: str) -> SearchProviderRejected:
    return {"state": "error", "error": {"code": code, "message": message}}


def failed() -> SearchProviderRejected:
    """The answer when a search provider action crashed."""
    return reject("INTERNAL", GENERIC_FAILURE)


async def on_get_search_provider(
    chat: OpenChat, _event: PanelAction
) -> SearchProviderResult:
    """The chosen provider."""
    return {"provider": chat.panel_actions.search.chosen()}


async def on_set_search_provider(
    chat: OpenChat, event: PanelAction
) -> SearchProviderResult:
    """Choose one provider for every chat."""
    try:
        payload = SetSearchProviderPayload.model_validate(event.payload)
    except ValidationError:
        return reject("BAD_PAYLOAD", "Unknown provider.")
    try:
        provider = chat.panel_actions.search.choose(payload.provider)
    except SearchProblem as problem:
        return reject(problem.code, problem.message)
    return {"state": "saved", "provider": provider}


# Panel actions answered over the chat socket itself: (chat, event) -> result
PANEL_ACTIONS = {
    LOAD_ACTION: on_get_search_provider,
    SET_ACTION: on_set_search_provider,
}
