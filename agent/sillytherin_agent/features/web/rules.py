"""The provider names, and the plain texts for a missing key or a failed search."""

from sillytherin_agent.features.web.constants import (
    SEARCH_PROVIDER_IDS,
    SEARCH_PROVIDER_LABELS,
)

NOT_AVAILABLE = "NOT_AVAILABLE"  # a search that could not be answered; BAD_PAYLOAD and WRITE_FAILED are the choice's codes


class SearchProblem(Exception):
    """A search or a choice that can't be done; `message` names the provider and the reason, never a key."""

    def __init__(self, message: str, code: str = NOT_AVAILABLE) -> None:
        super().__init__(message)
        self.message = message
        self.code = code


def check_search_provider(provider: str) -> str:
    """The provider id when it is one of the three; otherwise a BAD_PAYLOAD problem."""
    if provider not in SEARCH_PROVIDER_IDS:
        raise SearchProblem("Unknown provider.", "BAD_PAYLOAD")
    return provider


def missing_key_note(provider: str) -> str:
    """The note that starts the step result when the chosen provider has no key."""
    return f"{SEARCH_PROVIDER_LABELS[provider]} key missing, used DuckDuckGo. Add it in Settings → Tools."


def failure_message(provider: str, status: int | None) -> str:
    """The plain message for a rejected key (401/403), a used-up limit (402/429), or "not reachable"."""
    label = SEARCH_PROVIDER_LABELS[provider]
    if status in (401, 403):
        return f"{label} rejected the key. Check it in Settings → Tools."
    if status in (402, 429):
        return f"{label} says the limit is used up."
    return f"{label} isn't reachable right now."


def unreadable_message(provider: str) -> str:
    """The message when the provider answered with something that isn't a list of results."""
    return f"{SEARCH_PROVIDER_LABELS[provider]} gave an answer the app couldn't read."
