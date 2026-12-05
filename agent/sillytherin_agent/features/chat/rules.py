"""The Model and Effort pickers, Settings, and request options."""

from dataclasses import replace
from typing import TYPE_CHECKING

from sillytherin_agent import config
from sillytherin_agent.features.chat.schemas import (
    ChatLine,
    ModelSelection,
    PickerChoices,
    ToolStepLine,
    WorkGroupLine,
)
from sillytherin_agent.features.chat_history.constants import (
    DISPLAY_OUTPUT_KEY,
    HISTORY_PAGE_SIZE,
    STEP_TITLE_KEY,
    THINKING_KEY,
    WORK_LABEL_KEY,
)
from sillytherin_agent.features.kaggle.models import KaggleAccountStatus
from sillytherin_agent.features.kaggle.service import (
    KAGGLE_SWITCH_ID,
    kaggle_switch,
)
from sillytherin_agent.shared.ui import (
    FeatureToggles,
    Picker,
    PickerNote,
    PickerOption,
    SettingSwitch,
)

if TYPE_CHECKING:
    from sillytherin_agent.agent.models import ModelInfo

MODEL_MODE_ID = "model"
MODEL_MODE_NAME = "Model"
EFFORT_MODE_ID = "effort"
EFFORT_MODE_NAME = "Effort"
DEFAULT_LEVEL = "default"  # send no effort: the model decides
OFF_LEVEL = "off"
REASONING_PARAM = "reasoning"  # OpenRouter parameter a thinking model accepts


def picker_models(names: dict[str, str], default_model: str | None) -> dict[str, str]:
    """Model id -> label for the picker: A→Z by label inside what was given; the default first when one is named.

    The default is offered even when OpenRouter doesn't list it (or can't be reached) in an app with OpenRouter alone;
    with providers no default is named and only what the providers list is offered.
    """
    others = sorted(
        (
            (label, model_id)
            for model_id, label in names.items()
            if model_id != default_model
        )
    )
    first = (
        {default_model: names.get(default_model, default_model)}
        if default_model
        else {}
    )
    return {**first, **{model_id: label for label, model_id in others}}


def build_model_pickers(choices: PickerChoices, picks: ModelSelection) -> list[Picker]:
    """Model and Effort, each starting at this chat's pick.

    Effort is always sent with every configured label; each model option lists the levels it offers,
    so the page can show or hide Effort as soon as a model is picked.
    """
    return [
        build_model_picker(choices, picks.model),
        build_effort_picker(choices.levels, picks.effort),
    ]


def build_model_picker(choices: PickerChoices, picked: str) -> Picker:
    options = tuple(
        PickerOption(
            id=model_id,
            name=label,
            selected=model_id == picked,
            detail=choices.model_details.get(model_id, ""),
            effort_levels=choices.model_effort_levels.get(model_id, ()),
            group=choices.model_groups.get(model_id, ""),
        )
        for model_id, label in choices.models.items()
    )
    notes = tuple(
        PickerNote(group=group, text=text) for group, text in choices.notes.items()
    )
    return Picker(id=MODEL_MODE_ID, name=MODEL_MODE_NAME, options=options, notes=notes)


def build_effort_picker(levels: dict[str, str], picked: str) -> Picker:
    options = tuple(
        PickerOption(id=level, name=label, selected=level == picked)
        for level, label in levels.items()
    )
    return Picker(id=EFFORT_MODE_ID, name=EFFORT_MODE_NAME, options=options)


def effort_levels_for(
    model: "ModelInfo | None", configured_levels: dict[str, str]
) -> tuple[str, ...]:
    """The Effort level ids `model` offers, in config order; empty when it doesn't think."""
    if model is None or REASONING_PARAM not in model.params:
        return ()
    allowed = offered_level_ids(model, configured_levels)
    return tuple(level for level in configured_levels if level in allowed)


def offered_level_ids(
    model: "ModelInfo", configured_levels: dict[str, str]
) -> set[str]:
    # OpenRouter's "none" effort is our Off; a mandatory model can't turn thinking off
    can_turn_off = not model.thinking_mandatory
    always_offered = {DEFAULT_LEVEL} | ({OFF_LEVEL} if can_turn_off else set())
    if not model.supported_efforts:
        # a budget-based model: OpenRouter turns any effort into a thinking budget
        return always_offered | (set(configured_levels) - {OFF_LEVEL})
    return always_offered | set(model.supported_efforts)


def read_model_selection(
    modes: dict[str, str] | None, choices: PickerChoices, fallback: ModelSelection
) -> ModelSelection:
    """What a message picked; a value that isn't offered (or is missing) keeps the fallback,
    and an effort the picked model doesn't offer becomes the model's default."""
    sent = modes or {}
    model = offered_or(sent.get(MODEL_MODE_ID), choices.models, fallback.model)
    effort = offered_or(sent.get(EFFORT_MODE_ID), choices.levels, fallback.effort)
    model_levels = choices.model_effort_levels.get(model, ())
    is_level_unoffered = bool(model_levels) and effort not in model_levels
    return ModelSelection(
        model=model, effort=DEFAULT_LEVEL if is_level_unoffered else effort
    )


def offered_or(value: str | None, offered: dict[str, str], fallback: str) -> str:
    """`value` when it is one of the offered keys, else `fallback`: the browser can send anything."""
    return value if value in offered else fallback


SHOW_THINKING_ID = "show_thinking"
WEB_SEARCH_ID = "web_search"
NOTEBOOK_ID = "notebook"
NO_REASONING_REASON = "This model doesn't think before answering."
NO_TOOLS_REASON = "This model can't use tools."


def build_setting_switches(
    model_params: set[str], kaggle: KaggleAccountStatus
) -> list[SettingSwitch]:
    """Settings in reading order: Answers, Tools, then the Kaggle account."""
    # Kaggle is shown for every model: connecting needs no model feature
    return (
        build_answer_switches(model_params)
        + build_tool_switches(model_params)
        + [kaggle_switch(kaggle)]
    )


def build_answer_switches(model_params: set[str]) -> list[SettingSwitch]:
    """The Answers group: Show thinking, greyed with a reason when the model doesn't reason."""
    can_reason = "reasoning" in model_params
    return [
        SettingSwitch(
            id=SHOW_THINKING_ID,
            label="Show thinking",
            initial=can_reason,
            disabled=not can_reason,
            description="Show the model's reasoning above its answer."
            if can_reason
            else NO_REASONING_REASON,
        )
    ]


def build_tool_switches(model_params: set[str]) -> list[SettingSwitch]:
    """The Tools group: Web search and Notebook, greyed with a reason when the model can't use tools."""
    can_use_tools = "tools" in model_params
    return [
        SettingSwitch(
            id=WEB_SEARCH_ID,
            label="Web search",
            initial=config.settings().search_enabled and can_use_tools,
            disabled=not can_use_tools,
            description="Let the model search the internet and read pages when it needs to."
            if can_use_tools
            else NO_TOOLS_REASON,
        ),
        SettingSwitch(
            id=NOTEBOOK_ID,
            label="Notebook",
            initial=can_use_tools,
            disabled=not can_use_tools,
            description=(
                "Let the model read your project notebook and run code in it. Risky code asks first."
                if can_use_tools
                else NO_TOOLS_REASON
            ),
        ),
    ]


def keep_chat_choices(
    switches: list[SettingSwitch], chosen: FeatureToggles
) -> list[SettingSwitch]:
    """Start each switch at this chat's own choice, so re-sending Settings keeps what the user picked.

    The Kaggle switch is left as built: it shows the account, which is the same in every chat.
    Greyed rows are left as built too: a feature the model lacks stays off whatever was picked before.
    """
    return [
        replace(switch, initial=chosen[switch.id])
        if keeps_choice(switch, chosen)
        else switch
        for switch in switches
    ]


def keeps_choice(switch: SettingSwitch, chosen: FeatureToggles) -> bool:
    return switch.id in chosen and switch.id != KAGGLE_SWITCH_ID and not switch.disabled


def reasoning_body(
    effort: str, show_thinking: bool, can_reason: bool, kind: str = "openrouter"
) -> dict:
    """Build the `reasoning` request field from the Effort pick and the Show thinking switch."""
    if kind == "openai-compatible":
        return (
            {}
            if effort in (OFF_LEVEL, DEFAULT_LEVEL) or not can_reason
            else {"reasoning_effort": effort}
        )
    if not can_reason:
        return {}
    if effort == "off":
        return {"reasoning": {"enabled": False}}
    reasoning: dict = {}
    if effort != "default":
        reasoning["effort"] = effort
    if not show_thinking:
        reasoning["exclude"] = True
    return {"reasoning": reasoning} if reasoning else {}


def usable_settings(settings: FeatureToggles, model_params: set[str]) -> FeatureToggles:
    """The chat's settings with switches the model can't use turned off, so no tools go to a model without tools."""
    if "tools" in model_params:
        return settings
    return {**settings, WEB_SEARCH_ID: False, NOTEBOOK_ID: False}


def history_page(
    history: list[dict], before_index: int | None = None
) -> tuple[list[ChatLine], bool]:
    """Up to HISTORY_PAGE_SIZE visible messages before `before_index` (the newest page when None), oldest first.

    Also says whether older ones remain. Each line carries its `index` among all visible messages and, for a
    reply that did work, the group built from the stored tool rows.
    """
    lines = visible_lines(history)
    end = len(lines) if before_index is None else min(before_index, len(lines))
    start = max(0, end - HISTORY_PAGE_SIZE)
    return lines[start:end], start > 0


def visible_lines(history: list[dict]) -> list[ChatLine]:
    """What the user saw: their messages and the replies (with their work), without system notes or tool rows."""
    lines: list[ChatLine] = []
    work_rows: list[dict] = []  # the tool rows since the last question
    for entry in history:
        role = entry.get("role")
        if role == "user":
            work_rows = []
        elif role == "tool" or (role == "assistant" and entry.get("tool_calls")):
            work_rows.append(entry)
        if (
            role not in ("user", "assistant", "notice")
            or not entry.get("content")
            or entry.get("tool_calls")
        ):
            continue
        group = work_group_of(entry, work_rows) if role == "assistant" else None
        lines.append(
            ChatLine(
                role=role,
                text=entry["content"],
                interruption_reason=entry.get("interruption_reason"),
                index=len(lines),
                group=group,
            )
        )
    return lines


def work_group_of(reply: dict, work_rows: list[dict]) -> WorkGroupLine | None:
    names = {
        call["id"]: call["function"]["name"]
        for row in work_rows
        for call in row.get("tool_calls", [])
    }
    steps = [
        ToolStepLine(
            title=row.get(STEP_TITLE_KEY) or names.get(row["tool_call_id"], "Tool"),
            output=row.get(DISPLAY_OUTPUT_KEY) or row.get("content") or "",
        )
        for row in work_rows
        if row.get("role") == "tool"
    ]
    thinking, label = reply.get(THINKING_KEY, ""), reply.get(WORK_LABEL_KEY)
    if not steps and not thinking and label is None:
        return None
    return WorkGroupLine(label=label, thinking=thinking, steps=steps)
