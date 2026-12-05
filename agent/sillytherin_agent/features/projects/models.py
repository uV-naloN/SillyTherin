"""Project records and their database table."""

from dataclasses import dataclass
from typing import TypedDict

from sqlalchemy import CheckConstraint, Column, Integer, Table, Text

from sillytherin_agent.db.base import metadata
from sillytherin_agent.features.projects.constants import PROJECT_NAME_MAX


@dataclass
class Project:
    id: str  # safe slug, also the folder name
    name: str  # display name, any text (1-80 chars)
    created_at: str  # ISO 8601, UTC


class ProjectRef(TypedDict):
    id: str  # which workspace the panel shows (folder name)
    name: str  # friendly name for the header and project bar


projects = Table(
    "projects",
    metadata,
    Column("pk", Integer, primary_key=True),
    Column("slug", Text, nullable=False, unique=True),  # the project id and folder name
    Column("name", Text, nullable=False),  # display name
    Column("created_at", Text, nullable=False),  # ISO 8601 UTC text
    CheckConstraint(
        f"length(name) BETWEEN 1 AND {PROJECT_NAME_MAX}", name="name_length"
    ),
)
