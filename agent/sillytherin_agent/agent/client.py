"""The OpenRouter chat model for one message, with that message's model and thinking settings."""

from http import HTTPStatus

from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI
from langchain_openrouter import ChatOpenRouter
from openrouter.errors import BadRequestResponseError
from pydantic import SecretStr

from sillytherin_agent import config
from sillytherin_agent.agent.models import LlmConnection, ModelRequest

APP_TITLE = "SillyTherin"  # how OpenRouter names the app on the account's activity page
OPENAI_STYLE_TIMEOUT_SECONDS = 60  # no answer for this long counts as unreachable
OPENROUTER_RELAY_ERROR_MESSAGE = "Request path cannot be relayed"


def build_chat_model(request: ModelRequest, api_key: str | None) -> ChatOpenRouter:
    """The model for one message; no app URL is sent, so OpenRouter only learns the app's name."""
    return ChatOpenRouter(
        base_url=config.settings().openrouter_url,
        model=request.model,
        streaming=True,
        reasoning=request.thinking.get("reasoning"),
        openrouter_api_key=api_key,
        app_title=APP_TITLE,
        app_url=None,
    )


def build_connection_model(
    request: ModelRequest, connection: LlmConnection
) -> BaseChatModel:
    """The model for one message through `connection`: ChatOpenRouter for OpenRouter, ChatOpenAI for any OpenAI-style address."""
    if connection.kind == "openrouter":
        return build_chat_model(request, connection.api_key)
    return ChatOpenAI(
        base_url=connection.base_url,
        api_key=SecretStr(connection.api_key),
        model=connection.model,
        streaming=True,
        max_retries=0,
        timeout=OPENAI_STYLE_TIMEOUT_SECONDS,
        extra_body=request.thinking or None,
    )


def is_openrouter_relay_failure(error: Exception) -> bool:
    if (
        not isinstance(error, BadRequestResponseError)
        or error.status_code != HTTPStatus.BAD_REQUEST
    ):
        return False
    response_error = error.data.error
    return (
        response_error.code == HTTPStatus.BAD_REQUEST
        and response_error.message == OPENROUTER_RELAY_ERROR_MESSAGE
    )
