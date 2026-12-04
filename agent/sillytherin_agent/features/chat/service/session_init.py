"""What a chat starts with, and the pickers and Settings it shows for its model."""

from collections.abc import Callable

from sillytherin_agent import config
from sillytherin_agent.agent.catalog import ALL_ABILITIES, model_catalog, model_params
from sillytherin_agent.agent.models import ModelInfo
from sillytherin_agent.agent.ports import ChatState, SettingsView
from sillytherin_agent.features.chat.rules import (
    build_model_pickers,
    build_setting_switches,
    effort_levels_for,
    keep_chat_choices,
    picker_models,
)
from sillytherin_agent.features.chat.schemas import ModelSelection, PickerChoices
from sillytherin_agent.features.kaggle.models import KaggleAccountStatus
from sillytherin_agent.features.llm_provider.constants import OPENROUTER_ID
from sillytherin_agent.features.llm_provider.service import LlmProviderService
from sillytherin_agent.features.projects.constants import (
    DEFAULT_PROJECT_ID,
    PROJECT_KEY,
)
from sillytherin_agent.shared.ui import FeatureToggles, Picker, SettingSwitch

HISTORY_KEY = "history"
PICKS_KEY = "picks"
SETTINGS_KEY = "settings"
PAGE_NOTEBOOK_KEY = (
    "page_notebook"  # the notebook open in JupyterLab, when this chat works on it
)
IN_FLIGHT_KEY = "in_flight_turn"  # the running reply's InFlightTurn, so a shutdown can save its finished steps
FLUSHED_KEY = "turn_flushed"  # set once a shutdown saved the running reply; the turn must not save over it
WORK_KEY = (
    "turn_work"  # the last finished turn's TurnWork, until the saver has stored it
)
ABILITY_LABELS = (("reasoning", "thinks"), ("tools", "tools"))


def default_selection(
    project_id: str | None = None,
    offered: Callable[[str], bool] | None = None,
    llm: LlmProviderService | None = None,
) -> ModelSelection:
    """What a chat starts on: the workspace's remembered pick, else the OPENROUTER_MODEL pick when offered, else nothing.

    Without a provider service (an app with OpenRouter alone) the configured model is the pick, as it always was.
    """
    app_config = config.settings()
    if llm is None:
        return ModelSelection(
            model=app_config.model or "", effort=app_config.effort_default
        )
    remembered = llm.remembered(project_id) if project_id else None
    if remembered:
        return remembered
    initial = (
        app_config.model if app_config.model and llm.offers(app_config.model) else ""
    )
    return ModelSelection(model=initial, effort=app_config.effort_default)


def start_chat_values(chat: ChatState, llm: LlmProviderService | None = None) -> None:
    """A new chat: only the system prompt in its history; with providers its model is chosen when its pickers are built."""
    chat.set(
        HISTORY_KEY, [{"role": "system", "content": config.settings().system_prompt}]
    )
    chat.set(
        PICKS_KEY,
        default_selection()
        if llm is None
        else ModelSelection(model="", effort=config.settings().effort_default),
    )


def history_of(chat: ChatState) -> list[dict]:
    """The chat's history, system prompt first; empty before the chat has started."""
    history = chat.get(HISTORY_KEY)
    return history if isinstance(history, list) else []


def current_selection(chat: ChatState) -> ModelSelection:
    """This chat's Model and Effort picks, or the defaults before its first message."""
    picks = chat.get(PICKS_KEY)
    return picks if isinstance(picks, ModelSelection) else default_selection()


async def resolved_selection(
    chat: ChatState, llm: LlmProviderService | None
) -> ModelSelection:
    """The chat's picks; a chat that has none yet takes its workspace's remembered pick (or nothing) once the list is built."""
    picks = current_selection(chat)
    if llm is None or picks.model:
        return picks
    await llm.catalog()  # `remembered` and `offers` look at the list built last
    project_id = chat.get(PROJECT_KEY)
    chosen = default_selection(
        project_id
        if isinstance(project_id, str) and project_id
        else DEFAULT_PROJECT_ID,
        llm=llm,
    )
    if chosen.model:
        chat.set(PICKS_KEY, chosen)
    return chosen if chosen.model else picks


def feature_toggles(chat: ChatState) -> FeatureToggles:
    chosen = chat.get(SETTINGS_KEY)
    return chosen if isinstance(chosen, dict) else {}


async def picker_choices(service: LlmProviderService | None = None) -> PickerChoices:
    """What the pickers offer: every model of every provider with a working key, and the configured effort levels."""
    app_config = config.settings()
    if service is None:
        catalog = await model_catalog()
        names = {model.id: model.name for model in catalog.values()}
        return PickerChoices(
            models=picker_models(names, app_config.model or ""),
            levels=app_config.effort_levels,
            model_details=model_details(catalog),
            model_effort_levels={
                model_id: effort_levels_for(model, app_config.effort_levels)
                for model_id, model in catalog.items()
            },
        )
    groups = await service.catalog()
    models: dict[str, ModelInfo] = {}
    group_of: dict[str, str] = {}
    for group in groups:
        for wire_id, model in group.models.items():
            models[wire_id] = model
            group_of[wire_id] = group.label
    names = {wire_id: model.name for wire_id, model in models.items()}
    return PickerChoices(
        models=picker_models(names, None),
        levels=app_config.effort_levels,
        model_groups=group_of,
        notes={note.group: note.text for note in service.notes()},
        model_details=model_details(models),
        model_effort_levels={
            wire_id: effort_levels_for(model, app_config.effort_levels)
            for wire_id, model in models.items()
        },
    )


def model_details(models: dict[str, ModelInfo]) -> dict[str, str]:
    """Model id -> what it can do ("thinks · tools", "thinks", "tools" or ""), shown in the Model picker."""
    return {
        model_id: model_abilities(model.params) for model_id, model in models.items()
    }


def model_abilities(params: frozenset[str]) -> str:
    abilities = [label for param, label in ABILITY_LABELS if param in params]
    return " · ".join(abilities)


async def pickers_for(
    picks: ModelSelection, llm: LlmProviderService | None = None
) -> list[Picker]:
    """The chat box pickers at these picks; each model option lists the Effort levels it offers."""
    return build_model_pickers(await picker_choices(llm), picks)


async def abilities_of(wire_id: str, llm: LlmProviderService | None) -> set[str]:
    """Which request parameters the picked model supports: its OpenRouter listing, or every ability for another provider."""
    if llm is not None and not wire_id:
        return (
            set()
        )  # nothing is picked: no ability to offer, and no request to any provider
    if llm is None or llm.provider_of(wire_id) == OPENROUTER_ID:
        return await model_params(wire_id)
    return set(ALL_ABILITIES) if llm.offers(wire_id) else set()


async def switches_for(
    chat: ChatState, kaggle: KaggleAccountStatus, llm: LlmProviderService | None = None
) -> list[SettingSwitch]:
    """The Settings rows for this chat's model, with the Kaggle switch in `kaggle`'s state."""
    picks = await resolved_selection(chat, llm)
    return build_setting_switches(await abilities_of(picks.model, llm), kaggle=kaggle)


async def opening_controls(
    chat: ChatState,
    kaggle: KaggleAccountStatus,
    llm: LlmProviderService | None = None,
) -> tuple[list[Picker], list[SettingSwitch]]:
    """The pickers and Settings a new chat shows first; the switches' start values become its settings."""
    switches = await switches_for(chat, kaggle, llm)
    chat.set(SETTINGS_KEY, {switch.id: switch.initial for switch in switches})
    return await pickers_for(current_selection(chat), llm), switches


async def follow_model_change(
    chat: ChatState,
    view: SettingsView,
    kaggle: KaggleAccountStatus,
    llm: LlmProviderService | None = None,
) -> None:
    """A new model can change what the chat offers: re-send the pickers and Settings for it."""
    await view.show_pickers(await pickers_for(current_selection(chat), llm))
    chosen = feature_toggles(chat)
    switches = keep_chat_choices(await switches_for(chat, kaggle, llm), chosen)
    chat.set(SETTINGS_KEY, await view.show_settings(switches))
