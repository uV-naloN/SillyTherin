"""The provider_keys table and the row the service hands out."""

from dataclasses import dataclass

from sqlalchemy import CheckConstraint, Column, Integer, Table, Text

from sillytherin_agent.db.base import metadata
from sillytherin_agent.features.provider_keys.constants import (
    KEY_MAX_CHARS,
    KEY_MIN_CHARS,
)

provider_keys = Table(
    "provider_keys",
    metadata,
    Column("pk", Integer, primary_key=True),
    Column("provider", Text, nullable=False, unique=True),
    Column("api_key", Text, nullable=True),  # NULL = no key saved
    Column("saved_at", Text, nullable=True),  # UTC ISO text; never shown
    Column(
        "env_imported_at", Text, nullable=True
    ),  # set once the .env OpenRouter key was looked at
    CheckConstraint(
        f"api_key IS NULL OR length(api_key) BETWEEN {KEY_MIN_CHARS} AND {KEY_MAX_CHARS}",
        name="api_key_length",
    ),
)


@dataclass(frozen=True)
class ProviderKeyRow:
    """One provider's row as the page sees it: never the key itself."""

    provider: str
    masked: str | None  # "••••a1b2", or None when no key is saved
