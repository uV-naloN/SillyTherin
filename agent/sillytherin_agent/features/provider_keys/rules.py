"""What a pasted key must look like, and the mask the page shows."""

from http import HTTPStatus

from sillytherin_agent.features.provider_keys.constants import (
    BAD_KEY_MESSAGE,
    EMPTY_KEY_MESSAGE,
    KEY_MAX_CHARS,
    KEY_MIN_CHARS,
    KEY_REJECTED_REPLY,
    MASK_DOTS,
    NO_PROVIDER_KEY_REPLY,
    PROVIDER_IDS,
    PROVIDER_UNREACHABLE_REPLY,
    QUOTA_USED_UP_REPLY,
)

MASK_TAIL_CHARS = 4


class KeyProblem(Exception):
    """A pasted key that can't be saved; `code` is EMPTY_KEY, BAD_KEY, BAD_PAYLOAD or WRITE_FAILED."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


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


def no_key_reply(provider_label: str) -> str:
    """What the chat says when the picked model's provider has no saved key."""
    return NO_PROVIDER_KEY_REPLY.format(provider=provider_label)


def describe_provider_failure(provider_label: str, status: int | None) -> str:
    """What to do after a failed reply: 401/403 check the key, 429 check the plan, 5xx or None (unreachable) try later."""
    if status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
        return KEY_REJECTED_REPLY.format(provider=provider_label)
    if status == HTTPStatus.TOO_MANY_REQUESTS:
        return QUOTA_USED_UP_REPLY.format(provider=provider_label)
    return PROVIDER_UNREACHABLE_REPLY.format(
        provider=provider_label
    )  # a 5xx, a timeout, or anything else the provider did
