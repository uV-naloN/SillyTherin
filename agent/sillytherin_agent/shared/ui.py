"""Data shared by the chat, tool prompts, and browser controls."""

from dataclasses import dataclass
from typing import Literal

FeatureToggles = dict[str, bool]
ToastKind = Literal["info", "success", "warning", "error"]


@dataclass(frozen=True)
class Choice:
    """One button under a prompt: `id` comes back when it is clicked, `label` is what it says."""

    id: str
    label: str


@dataclass(frozen=True)
class SettingSwitch:
    """One on/off row in Settings."""

    id: str  # the key the chosen value comes back under
    label: str
    initial: bool  # where the switch starts when Settings opens
    disabled: bool  # greyed out because the picked model lacks the feature
    description: str  # what the switch does, or why it is greyed out


@dataclass(frozen=True)
class PickerOption:
    """One choice in a chat box picker."""

    id: str  # the value sent back with the message
    name: str  # the label shown to the user
    selected: bool
    detail: str = (
        ""  # what a model can do, e.g. "thinks · tools"; empty for effort levels
    )
    effort_levels: tuple[
        str, ...
    ] = ()  # the Effort level ids this model offers; empty = it does not think
    group: str = ""  # the provider's label, shown as a heading over its models; empty = no heading


@dataclass(frozen=True)
class PickerNote:
    """A line shown under a picker's list, for one group of it."""

    group: str  # the heading it belongs to
    text: str


@dataclass(frozen=True)
class Picker:
    """A chat box picker, such as Model or Effort."""

    id: str  # the key the picked value comes back under
    name: str
    options: tuple[PickerOption, ...]
    notes: tuple[
        PickerNote, ...
    ] = ()  # why a group is missing, e.g. a provider whose list could not be loaded
