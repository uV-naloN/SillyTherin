"""What the agent engine needs about the model: how a round calls it, what the catalog says, why a reply ended early."""

from dataclasses import dataclass, field
from typing import Literal

from langchain_core.tools import BaseTool

ProviderKind = Literal["openrouter", "openai-compatible"]


@dataclass(frozen=True)
class ProviderSpec:
    """One provider as `config.toml [providers.<id>]` describes it; the address never comes from the page."""

    id: str
    label: str  # the heading in the Model list, e.g. "OpenAI API"
    kind: ProviderKind  # "openrouter" keeps its own client; "openai-compatible" is any OpenAI-style address
    base_url: str
    key_id: str  # the provider_keys row that holds its key


@dataclass(frozen=True)
class LlmConnection:
    """Where one message goes: the provider's address, its key and the model id the provider knows."""

    kind: ProviderKind
    base_url: str
    api_key: str = field(repr=False)
    model: str


@dataclass(frozen=True)
class ModelRequest:
    """How every round of one turn calls the model."""

    model: str  # OpenRouter model id
    tools: list[BaseTool]
    thinking: dict  # reasoning_body(): {"reasoning": {...}} or {} for a model that doesn't think
    connection: LlmConnection | None = (
        None  # the provider this model is called through; None = OpenRouter with its saved key
    )


@dataclass(frozen=True)
class ModelInfo:
    """One OpenRouter model as the app needs it."""

    id: str
    name: str
    params: frozenset[str]
    thinking_mandatory: bool = (
        False  # OpenRouter reasoning.mandatory: thinking cannot be turned off
    )
    supported_efforts: tuple[
        str, ...
    ] = ()  # OpenRouter reasoning.supported_efforts; empty = budget-based
    default_effort: str | None = None  # OpenRouter reasoning.default_effort


ReplyInterruptionReason = Literal["openrouter_relay_failed", "app_stopped"]
