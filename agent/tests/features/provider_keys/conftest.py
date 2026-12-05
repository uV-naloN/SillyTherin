"""Shared setup for the provider key tests: a fresh workspace database and fake keys only."""

import asyncio
from functools import wraps

import pytest

from sillytherin_agent.db import engine as db
from sillytherin_agent.features.provider_keys.repository import SqlProviderKeys
from sillytherin_agent.features.provider_keys.service import ProviderKeyService

FIRST_KEY = "fake-key-a1b2"
SECOND_KEY = "other-key-c3d4"
NOW = "2026-01-01T00:00:00Z"


@pytest.fixture
def root(tmp_path):
    workspace_root = tmp_path / "workspaces"
    yield workspace_root
    db.close_database(workspace_root)


@pytest.fixture
def repository(root) -> SqlProviderKeys:
    return SqlProviderKeys(root, lambda: NOW)


@pytest.fixture
def service(repository) -> ProviderKeyService:
    return ProviderKeyService(repository)


def mask_of(rows, provider: str) -> str | None:
    return next(row.masked for row in rows if row.provider == provider)


def sync(test):
    """Run an async test body to the end; pytest here has no async plugin."""

    @wraps(test)
    def run_test(*arguments, **keywords):
        return asyncio.run(test(*arguments, **keywords))

    return run_test
