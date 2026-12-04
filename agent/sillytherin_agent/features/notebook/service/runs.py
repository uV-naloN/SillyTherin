"""Run locks and the outcome of a model-started run."""

import asyncio
from enum import Enum


class ProjectRunLocks:
    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}

    def for_project(self, project_id: str) -> asyncio.Lock:
        return self._locks.setdefault(project_id, asyncio.Lock())


class NotebookRunOutcome(Enum):
    RESTART_REQUIRED = "restart_required"
