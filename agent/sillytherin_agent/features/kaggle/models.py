"""Kaggle account, sign-in, listing, and download data."""

from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Literal

AccountState = Literal["disconnected", "connecting", "connected"]


@dataclass(frozen=True)
class KaggleAccountStatus:
    """What Settings shows; never holds a token."""

    state: AccountState
    username: str | None = None
    notice: str | None = None


class KaggleImportError(StrEnum):
    STALE_PROJECT = "STALE_PROJECT"
    STALE_APPROVAL = "STALE_APPROVAL"


@dataclass(frozen=True)
class KaggleImportSelection:
    project_id: str
    project_generation: int
    account_generation: int
    ref: str


@dataclass(frozen=True)
class KaggleApprovalOffer:
    selection: KaggleImportSelection
    dataset_name: str
    revision: str
    download_bytes: int


ApproveKaggleImport = Callable[[KaggleApprovalOffer], Awaitable[bool]]


@dataclass(frozen=True)
class CachedAccessToken:
    token: str = field(repr=False)
    refresh_at: float  # monotonic seconds


@dataclass(frozen=True)
class BrowserReply:
    status: int
    text: str


ListingState = Literal["listed", "not_connected", "signed_out", "unreachable"]


@dataclass(frozen=True)
class OwnedDataset:
    """One row of the window."""

    title: str  # first line; searched
    ref: str  # "owner/slug": second line; what a later download uses
    total_bytes: int | None  # Size column; None when Kaggle doesn't say
    licence: str | None  # Licence column, as Kaggle names it
    last_updated: str | None  # Updated column, ISO-8601 UTC


@dataclass(frozen=True)
class MyDatasetsAnswer:
    """What the window shows; rows only when listed, so a failure never leaves an old or half list."""

    state: ListingState
    username: str | None = None
    datasets: list[OwnedDataset] = field(default_factory=list)
    is_truncated: bool = False

    def to_page(self) -> dict:
        """The answer as the page receives it."""
        return asdict(self)


CallbackOutcome = Literal["code", "cancelled", "timed_out"]


@dataclass(frozen=True)
class CallbackResult:
    """How the browser hand-off ended; `code` is set only when the user approved."""

    outcome: CallbackOutcome
    code: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class KaggleFileDownload:
    ref: str
    revision: str
    path: str
    size_bytes: int
    account_generation: int


@dataclass(frozen=True)
class OAuthClient:
    """The app's registered Kaggle client and where Kaggle sends the browser back to."""

    client_id: str
    redirect_uri: str


@dataclass(frozen=True)
class PkcePair:
    """A random verifier the app keeps, and its SHA-256 challenge that goes in the browser link."""

    verifier: str = field(repr=False)
    challenge: str


@dataclass(frozen=True)
class TokenGrant:
    """What Kaggle's token endpoint answered. Lives in memory only."""

    access_token: str = field(repr=False)
    refresh_token: str | None = field(repr=False)
    expires_in_seconds: int
    username: str | None


@dataclass(frozen=True)
class SavedSignIn:
    """What is kept between app restarts."""

    client_id: str
    refresh_token: str = field(repr=False)
    username: str
    connected_at: str  # ISO 8601 UTC, from clock.utc_now
