"""Browser payloads for Settings → Providers."""

from typing import Annotated, Literal, TypedDict

from pydantic import ConfigDict, Field, SecretStr

from sillytherin_agent.shared.wire import PageEvent

PROVIDER_ID_MAX = 32


class SaveKeyPayload(PageEvent):
    """`pk_save`: the pasted key. Never logged, stored in a page answer or echoed back."""

    model_config = ConfigDict(
        extra="ignore", strict=True, frozen=True, hide_input_in_errors=True
    )

    provider: Annotated[
        str, Field(min_length=1, max_length=PROVIDER_ID_MAX)
    ]  # one of the five provider ids
    key: Annotated[
        SecretStr, Field(max_length=4096)
    ]  # the secret as pasted; the rules trim and check it


class RemoveKeyPayload(PageEvent):
    """`pk_remove`: which provider's key to remove."""

    provider: Annotated[str, Field(min_length=1, max_length=PROVIDER_ID_MAX)]


class ProviderKeyView(TypedDict):
    provider: str  # the row
    masked: str | None  # four dots + last four characters; None = "No key saved"


class ProviderKeyError(TypedDict):
    code: str  # EMPTY_KEY, BAD_KEY, BAD_PAYLOAD or WRITE_FAILED
    message: str  # one line for the row; never contains a key


class KeysListed(TypedDict):
    providers: list[ProviderKeyView]


class KeySaved(TypedDict):
    state: Literal["saved"]
    providers: list[ProviderKeyView]


class KeyRemoved(TypedDict):
    state: Literal["removed"]
    providers: list[ProviderKeyView]


class KeyRejected(TypedDict):
    state: Literal["error"]
    error: ProviderKeyError


KeyActionResult = KeysListed | KeySaved | KeyRemoved | KeyRejected
