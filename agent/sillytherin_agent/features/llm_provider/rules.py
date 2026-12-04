"""How a model id names its provider, and the texts about a switch or an unavailable list."""

from sillytherin_agent.features.llm_provider.constants import (
    OPENROUTER_ID,
    SWITCH_NOTICE,
    UNAVAILABLE_NOTE,
    WIRE_SEPARATOR,
)


def split_wire_id(wire_id: str, provider_ids: set[str]) -> tuple[str, str]:
    """(provider id, model id) of a picked model; an id without a configured provider prefix is OpenRouter's."""
    prefix, separator, model_id = wire_id.partition(WIRE_SEPARATOR)
    if separator and "/" not in prefix and prefix in provider_ids:
        return prefix, model_id
    return OPENROUTER_ID, wire_id


def switch_notice(model_name: str, provider_label: str) -> str:
    """The line written under the last message when a chat moves to another model."""
    return SWITCH_NOTICE.format(model=model_name, provider=provider_label)


def unavailable_note(provider_label: str) -> str:
    """The line shown when a provider has a saved key but its model list could not be loaded."""
    return UNAVAILABLE_NOTE.format(provider=provider_label)
