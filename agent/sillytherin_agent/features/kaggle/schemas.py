"""Browser payloads for the Kaggle sign-in and dataset picker."""

from typing import Annotated, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field

from sillytherin_agent.features.projects.constants import PROJECT_ID_MAX, PROJECT_ID_RE
from sillytherin_agent.shared.wire import ServerEvent


class KaggleDownloadPayload(BaseModel):
    """A picker selection; the socket, not this DTO, chooses the destination."""

    model_config = ConfigDict(extra="ignore", strict=True, frozen=True)

    project_id: Annotated[
        str, Field(min_length=1, max_length=PROJECT_ID_MAX, pattern=PROJECT_ID_RE)
    ]
    ref: Annotated[
        str,
        Field(
            max_length=200,
            pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*/[A-Za-z0-9][A-Za-z0-9_-]*$",
        ),
    ]


class KaggleDownloadAccepted(TypedDict):
    state: Literal["accepted"]
    dataset_id: str  # public project dataset ID, not the pool ID


class KaggleDownloadSkipped(TypedDict):
    state: Literal["skipped"]


class KaggleDownloadError(TypedDict):
    code: str
    message: str  # sanitized one-line text for the picker


class KaggleDownloadRejected(TypedDict):
    state: Literal["error"]
    error: KaggleDownloadError


class KagglePopup(ServerEvent):
    type: Literal["kaggle.popup"] = "kaggle.popup"
    state: Literal["waiting", "connected", "failed"]
    authorize_url: str
    message: str


KaggleDownloadResult = (
    KaggleDownloadAccepted | KaggleDownloadSkipped | KaggleDownloadRejected
)
