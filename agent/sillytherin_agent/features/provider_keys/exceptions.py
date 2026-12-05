"""What can go wrong with a pasted key, and the plain replies for a missing or failing provider key."""

from http import HTTPStatus

from sillytherin_agent.features.provider_keys.constants import (
    KEY_REJECTED_REPLY,
    NO_PROVIDER_KEY_REPLY,
    PROVIDER_UNREACHABLE_REPLY,
    QUOTA_USED_UP_REPLY,
)


class KeyProblem(Exception):
    """A pasted key that can't be saved; `code` is EMPTY_KEY, BAD_KEY, BAD_PAYLOAD or WRITE_FAILED."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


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
