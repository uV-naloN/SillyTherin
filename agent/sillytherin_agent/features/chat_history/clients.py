"""Model-backed short title writer for the first user message of a chat."""

from collections.abc import Callable

from sillytherin_agent.agent.client import build_chat_model, build_connection_model
from sillytherin_agent.agent.models import LlmConnection, ModelRequest
from sillytherin_agent.features.chat_history.constants import (
    TITLE_INSTRUCTION,
    TITLE_MAX_OUTPUT_TOKENS,
)


class OpenRouterTitleWriter:
    """Requests a short one-line summary of the first message without tools or thinking."""

    def __init__(
        self,
        openrouter_key: Callable[[], str | None],
        connection_for: Callable[[str], LlmConnection | None] | None = None,
    ) -> None:
        self._openrouter_key = (
            openrouter_key  # the saved key, asked each time; None = no key yet
        )
        self._connection_for = connection_for  # the picked model's provider, address and key; None = OpenRouter only

    async def summarise(self, first_message: str, model: str) -> str:
        connection = self._connection_for(model) if self._connection_for else None
        api_key = (
            connection.api_key
            if connection
            else None
            if self._connection_for
            else self._openrouter_key()
        )
        if api_key is None:
            return ""  # no key, no request: the chat keeps its default title
        request = ModelRequest(
            model=connection.model if connection else model,
            tools=[],
            thinking={},
            connection=connection,
        )
        is_other_provider = connection is not None and connection.kind != "openrouter"
        chat_model = (
            build_connection_model(request, connection)
            if connection and is_other_provider
            else build_chat_model(request, api_key)
        )
        client = chat_model.bind(max_tokens=TITLE_MAX_OUTPUT_TOKENS)
        response = await client.ainvoke(
            [
                {"role": "system", "content": TITLE_INSTRUCTION},
                {"role": "user", "content": first_message},
            ]
        )
        content = getattr(response, "content", "")
        return content if isinstance(content, str) else ""
