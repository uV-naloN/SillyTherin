"""The one object other features use to read and save an app-wide choice."""

from sqlalchemy.exc import SQLAlchemyError

from sillytherin_agent.features.app_settings.exceptions import SettingsWriteFailed
from sillytherin_agent.features.app_settings.repository import SqlAppSettings


class AppSettings:
    """Reads and saves one value per setting name; the caller checks that the value makes sense."""

    def __init__(self, repository: SqlAppSettings) -> None:
        self._repository = repository

    def get(self, name: str) -> str | None:
        """The stored value, or None when it was never chosen."""
        return self._repository.get(name)

    def put(self, name: str, value: str) -> None:
        """Save or replace one value; SettingsWriteFailed when the database can't be written."""
        try:
            self._repository.put(name, value)
        except (SQLAlchemyError, OSError):
            raise SettingsWriteFailed from None
