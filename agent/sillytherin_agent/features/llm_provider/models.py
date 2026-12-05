"""What the merged model list is made of."""

from dataclasses import dataclass

from sillytherin_agent.agent.models import ModelInfo


@dataclass(frozen=True)
class ModelSelection:
    """What one chat or workspace has picked in the chat box pickers; an empty `model` means nothing is picked."""

    model: str  # wire id
    effort: str


@dataclass(frozen=True)
class ModelGroup:
    """One provider's models, shown under one heading in the Model list."""

    provider_id: str
    label: str  # the heading, e.g. "OpenAI API"
    models: dict[str, ModelInfo]  # wire id -> model


@dataclass(frozen=True)
class GroupNote:
    """A line under the Model list about a provider whose list could not be loaded."""

    group: str  # the provider's label
    text: str
