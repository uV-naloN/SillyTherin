"""The one object the app uses for provider keys: list, save, remove, and read the OpenRouter key for a reply."""

import asyncio
import logging

from sqlalchemy.exc import SQLAlchemyError

from sillytherin_agent.features.provider_keys.constants import (
    ENV_PLACEHOLDER,
    PROVIDER_IDS,
    WRITE_FAILED_MESSAGE,
)
from sillytherin_agent.features.provider_keys.exceptions import KeyProblem
from sillytherin_agent.features.provider_keys.models import ProviderKeyRow
from sillytherin_agent.features.provider_keys.repository import (
    OPENROUTER,
    SqlProviderKeys,
)
from sillytherin_agent.features.provider_keys.rules import (
    check_provider,
    clean_key,
    mask_key,
)

log = logging.getLogger(__name__)


class ProviderKeyService:
    """Hands out masks to the page; only key_for() returns a full key, and only to the server's own code."""

    def __init__(self, repository: SqlProviderKeys) -> None:
        self._repository = repository
        self._write_lock = asyncio.Lock()

    def statuses(self) -> list[ProviderKeyRow]:
        """All five rows in page order, each with its mask or None."""
        saved = self._repository.saved_keys()
        return [
            ProviderKeyRow(
                provider, mask_key(saved[provider]) if provider in saved else None
            )
            for provider in PROVIDER_IDS
        ]

    async def save(self, provider: str, pasted_key: str) -> list[ProviderKeyRow]:
        """Check, then save or replace; the rows after the change."""
        check_provider(provider)
        key = clean_key(pasted_key)
        async with self._write_lock:
            try:
                self._repository.put(provider, key)
            except (SQLAlchemyError, OSError):
                raise KeyProblem("WRITE_FAILED", WRITE_FAILED_MESSAGE) from None
        return self.statuses()

    async def remove(self, provider: str) -> list[ProviderKeyRow]:
        """Remove one key; harmless when nothing is saved."""
        check_provider(provider)
        async with self._write_lock:
            try:
                self._repository.clear(provider)
            except (SQLAlchemyError, OSError):
                raise KeyProblem("WRITE_FAILED", WRITE_FAILED_MESSAGE) from None
        return self.statuses()

    def key_for(self, provider: str) -> str | None:
        """The full saved key for server-side use, or None. Never sent to the page."""
        return self._repository.saved_keys().get(provider)

    def import_env_key_once(self, env_value: str | None) -> None:
        """At startup: bring the .env OpenRouter key in, once, if nothing is saved; never twice."""
        if self._repository.env_import_done():
            return
        key = self._usable_env_key(env_value)
        if key is not None and OPENROUTER not in self._repository.saved_keys():
            self._repository.put(OPENROUTER, key)
        self._repository.mark_env_import_done()

    @staticmethod
    def _usable_env_key(env_value: str | None) -> str | None:
        pasted = (env_value or "").strip()
        if not pasted or pasted == ENV_PLACEHOLDER:
            return None
        try:
            return clean_key(pasted)
        except KeyProblem:
            log.warning(
                "The OPENROUTER_API_KEY in .env isn't a valid key, so it was not brought in."
            )
            return None
