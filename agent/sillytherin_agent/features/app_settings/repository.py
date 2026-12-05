"""The app_settings table in the app database."""

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert

from sillytherin_agent.db import engine as db
from sillytherin_agent.features.app_settings.models import app_settings


class SqlAppSettings:
    """One value per setting name; a missing row means the setting was never chosen."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def get(self, name: str) -> str | None:
        """The stored value, or None."""
        with db.database_for(self._root).connect() as connection:
            return connection.execute(
                select(app_settings.c.value).where(app_settings.c.name == name)
            ).scalar_one_or_none()

    def put(self, name: str, value: str) -> None:
        """Save or replace one value in one transaction."""
        upsert = (
            insert(app_settings)
            .values(name=name, value=value)
            .on_conflict_do_update(
                index_elements=[app_settings.c.name], set_={"value": value}
            )
        )
        with db.database_for(self._root).begin() as connection:
            connection.execute(upsert)
