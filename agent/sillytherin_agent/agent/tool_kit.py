"""Input validation, approval prompts and step titles shared by the agent's tools."""

import json
from typing import Annotated, Any
from urllib.parse import unquote, urlparse

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, ToolException
from pydantic import AfterValidator, BaseModel, ConfigDict, ValidationError

from sillytherin_agent.agent.context import this_chat
from sillytherin_agent.agent.middleware.model_tool_calls import INVALID_ARGUMENTS_FIELD
from sillytherin_agent.shared.errors import WorkspaceError
from sillytherin_agent.shared.ui import Choice


class ToolArguments(BaseModel):
    """Strict arguments: an unknown field or a wrong type is rejected before the tool runs.

    `runtime` is filled by the agent, never by the model; LangChain leaves it out of the model's schema.
    """

    model_config = ConfigDict(extra="forbid", strict=True, arbitrary_types_allowed=True)

    runtime: ToolRuntime[Any]


def reject_blank(text: str) -> str:
    if not text.strip():
        raise ValueError("must not be blank")
    return text


def reject_blank_and_trim(text: str) -> str:
    return reject_blank(text).strip()


NonBlankText = Annotated[str, AfterValidator(reject_blank)]
TrimmedText = Annotated[str, AfterValidator(reject_blank_and_trim)]


APPROVAL_TIMEOUT_SECONDS = 120

RUN_CHOICE = Choice("run", "Run")
SKIP_CHOICE = Choice("skip", "Skip")
DELETE_CHOICE = Choice("delete", "Delete")
KEEP_CHOICE = Choice("keep", "Keep")
DOWNLOAD_CHOICE = Choice("download", "Download")
DOWNLOAD_AGAIN_CHOICE = Choice("download_again", "Download again")

RUN_OR_SKIP = (RUN_CHOICE, SKIP_CHOICE)
DELETE_OR_KEEP = (DELETE_CHOICE, KEEP_CHOICE)
DOWNLOAD_OR_SKIP = (DOWNLOAD_CHOICE, SKIP_CHOICE)
DOWNLOAD_AGAIN_OR_SKIP = (DOWNLOAD_AGAIN_CHOICE, SKIP_CHOICE)


async def ask_choice(
    question: str, choices: tuple[Choice, ...], accepted: Choice
) -> bool:
    """Show the question with its choices; True only when the user picks `accepted`."""
    answer = await this_chat().asker.ask_choice(
        question, choices, APPROVAL_TIMEOUT_SECONDS
    )
    return answer == accepted.id


def error_json(error: WorkspaceError) -> str:
    """The error with its structured details, for the model to act on."""
    return json.dumps(
        {"error": error.code, "message": error.message, **(error.details or {})}
    )


TITLE_MAX = 50  # longest title text before it's cut with "…"


def shorten(text: str, limit: int = TITLE_MAX) -> str:
    """Cut text to `limit` characters, ending in "…" if it was longer."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def short_url(url: str, limit: int = TITLE_MAX) -> str:
    """Site name plus the last part of the path, e.g.
    "medium.com › top-10-machine-learning-algorithms-in-2026-…"."""
    parts = urlparse(url)
    if not parts.hostname:
        return shorten(url, limit)
    site = parts.hostname.removeprefix("www.")
    last = unquote(parts.path.rstrip("/").rsplit("/", 1)[-1])
    if not last:
        return shorten(site, limit)
    return shorten(f"{site} › {last}", limit)


TOOL_FAILURE_PREFIX = "Tool failed: "
INVALID_TOOL_ARGUMENTS = f"{TOOL_FAILURE_PREFIX}Invalid tool arguments."
UNEXPECTED_TOOL_FAILURE = "Could not complete the tool call."
MAX_TOOL_ERROR_CHARS = 2000


def with_safe_error_text(native_tool: BaseTool) -> BaseTool:
    """The tool answers bad arguments and its own expected failures as error results the model can read."""
    # Set on the tool, not the boundary: LangChain formats these before the boundary sees them,
    # and its default validation text repeats the model's input.
    native_tool.handle_validation_error = explain_invalid_arguments
    native_tool.handle_tool_error = explain_expected_failure
    return native_tool


def explain_invalid_arguments(error: ValidationError) -> str:
    problems = error.errors(include_input=False, include_url=False)
    if any(INVALID_ARGUMENTS_FIELD in problem["loc"] for problem in problems):
        return INVALID_TOOL_ARGUMENTS  # the streamed arguments were not JSON; the marker field means nothing to the model
    reasons = "; ".join(
        f"{field_path(problem['loc'])}: {problem['msg']}" for problem in problems
    )
    return f"{TOOL_FAILURE_PREFIX}Invalid tool arguments ({reasons})."


def field_path(location: tuple[int | str, ...]) -> str:
    return ".".join(str(part) for part in location) or "arguments"


def explain_expected_failure(error: ToolException) -> str:
    return f"{TOOL_FAILURE_PREFIX}{str(error)[:MAX_TOOL_ERROR_CHARS]}"
