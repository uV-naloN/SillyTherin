"""Manage projects and bind chat sessions to them."""

from pathlib import Path
from typing import Protocol

from sillytherin_agent import config
from sillytherin_agent.features.projects import repository
from sillytherin_agent.features.projects.constants import (
    DEFAULT_PROJECT_ID,
    DEFAULT_PROJECT_NAME,
    PROJECT_GENERATION_KEY,
    PROJECT_KEY,
)
from sillytherin_agent.features.projects.models import Project


class ProjectSession(Protocol):
    def get(self, key: str, default: object = None) -> object: ...

    def set(self, key: str, value: object) -> None: ...


def create_project(
    name: str, root: Path | None = None, project_id: str | None = None
) -> Project:
    return repository.create_project(name, root, project_id)


def list_projects(root: Path | None = None) -> list[Project]:
    return repository.list_projects(root)


def get_project(project_id: str, root: Path | None = None) -> Project:
    return repository.get_project(project_id, root)


def project_dir(project_id: str, root: Path | None = None) -> Path:
    return repository.project_dir(project_id, root)


def ensure_default_project(root: Path | None = None) -> Project:
    """Create the `default` project on first start; return the project to open."""
    root = config.workspace_root(root)
    projects = list_projects(root)
    if not projects:
        return create_project(DEFAULT_PROJECT_NAME, root, project_id=DEFAULT_PROJECT_ID)
    return next((p for p in projects if p.id == DEFAULT_PROJECT_ID), projects[0])


def session_project(session: ProjectSession, root: Path) -> str:
    """Load the default project only when this session has no binding."""
    project_id = session.get(PROJECT_KEY)
    if isinstance(project_id, str) and project_id:
        return project_id
    default_project_id = ensure_default_project(root).id
    session.set(PROJECT_KEY, default_project_id)
    return default_project_id


def set_active_project(session: ProjectSession, project_id: str) -> None:
    if session.get(PROJECT_KEY) != project_id:
        session.set(PROJECT_GENERATION_KEY, project_generation(session) + 1)
        session.set(PROJECT_KEY, project_id)


def project_generation(session: ProjectSession) -> int:
    generation = session.get(PROJECT_GENERATION_KEY)
    return generation if isinstance(generation, int) else 0
