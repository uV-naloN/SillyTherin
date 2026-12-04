"""The provider_keys table in the workspace database."""

from collections.abc import Callable
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.dialects.sqlite import insert

from sillytherin_agent.db import engine as db
from sillytherin_agent.features.provider_keys.constants import PROVIDER_IDS
from sillytherin_agent.features.provider_keys.models import provider_keys

OPENROUTER = "openrouter"


class SqlProviderKeys:
    """Reads and writes one row per provider. Each write is one transaction."""

    def __init__(self, root: Path, clock: Callable[[], str]) -> None:
        self._root = root
        self._clock = clock

    def saved_keys(self) -> dict[str, str]:
        """provider id → saved key, for the five known providers that have one."""
        with db.database_for(self._root).connect() as connection:
            rows = connection.execute(
                select(provider_keys.c.provider, provider_keys.c.api_key).where(
                    provider_keys.c.api_key.is_not(None)
                )
            )
            return {provider: key for provider, key in rows if provider in PROVIDER_IDS}

    def put(self, provider: str, key: str) -> None:
        """Save or replace one provider's key."""
        now = self._clock()
        insertion = insert(provider_keys).values(
            provider=provider, api_key=key, saved_at=now
        )
        upsert = insertion.on_conflict_do_update(
            index_elements=[provider_keys.c.provider],
            set_={"api_key": key, "saved_at": now},
        )
        with db.database_for(self._root).begin() as connection:
            connection.execute(upsert)

    def clear(self, provider: str) -> None:
        """Remove one provider's key; the row and its import mark stay."""
        with db.database_for(self._root).begin() as connection:
            connection.execute(
                update(provider_keys)
                .where(provider_keys.c.provider == provider)
                .values(api_key=None, saved_at=None)
            )

    def env_import_done(self) -> bool:
        """True once the .env OpenRouter key was looked at."""
        with db.database_for(self._root).connect() as connection:
            marked = connection.execute(
                select(provider_keys.c.env_imported_at).where(
                    provider_keys.c.provider == OPENROUTER
                )
            ).scalar_one_or_none()
        return marked is not None

    def mark_env_import_done(self) -> None:
        """Remember that the .env key was handled, so a removed key never comes back."""
        now = self._clock()
        insertion = insert(provider_keys).values(
            provider=OPENROUTER, env_imported_at=now
        )
        upsert = insertion.on_conflict_do_update(
            index_elements=[provider_keys.c.provider], set_={"env_imported_at": now}
        )
        with db.database_for(self._root).begin() as connection:
            connection.execute(upsert)
