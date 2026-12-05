"""What a pasted key must look like, and the mask the page shows."""

from sillytherin_agent.features.provider_keys.constants import (
    BAD_KEY_MESSAGE,
    EMPTY_KEY_MESSAGE,
    KEY_MAX_CHARS,
    KEY_MIN_CHARS,
    MASK_DOTS,
    PROVIDER_IDS,
)
from sillytherin_agent.features.provider_keys.exceptions import KeyProblem

MASK_TAIL_CHARS = 4


def check_provider(provider: str) -> str:
    """The provider id when it is one of the five; otherwise a BAD_PAYLOAD problem."""
    if provider not in PROVIDER_IDS:
        raise KeyProblem("BAD_PAYLOAD", "Unknown provider.")
    return provider


def clean_key(pasted: str) -> str:
    """The pasted key trimmed, or a problem when it can't be a key."""
    key = pasted.strip()
    if not key:
        raise KeyProblem("EMPTY_KEY", EMPTY_KEY_MESSAGE)
    has_odd_character = any(
        character.isspace() or not character.isprintable() for character in key
    )
    if has_odd_character or not KEY_MIN_CHARS <= len(key) <= KEY_MAX_CHARS:
        raise KeyProblem("BAD_KEY", BAD_KEY_MESSAGE)
    return key


def mask_key(key: str) -> str:
    """Four dots plus the last four characters, e.g. "••••a1b2"."""
    return f"{MASK_DOTS}{key[-MASK_TAIL_CHARS:]}"


def hide_key(text: str, key: str | None) -> str:
    """The text with every copy of the key replaced by dots, for any text that may be shown or saved."""
    return text.replace(key, MASK_DOTS) if key else text
