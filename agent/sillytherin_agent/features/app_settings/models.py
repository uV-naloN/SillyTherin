"""The app_settings table: one row per app-wide choice, shared by every workspace and chat."""

from sqlalchemy import CheckConstraint, Column, Integer, Table, Text

from sillytherin_agent.db.base import metadata
from sillytherin_agent.features.app_settings.constants import (
    SETTING_NAME_MAX,
    SETTING_VALUE_MAX,
)

app_settings = Table(
    "app_settings",
    metadata,
    Column("pk", Integer, primary_key=True),
    Column("name", Text, nullable=False, unique=True),
    Column("value", Text, nullable=False),
    CheckConstraint(
        f"length(name) BETWEEN 1 AND {SETTING_NAME_MAX}", name="name_length"
    ),
    CheckConstraint(f"length(value) <= {SETTING_VALUE_MAX}", name="value_length"),
)
