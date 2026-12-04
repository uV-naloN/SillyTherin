"""The app_settings table: one value per name, kept across a restart."""

import pytest
from sqlalchemy import insert
from sqlalchemy.exc import IntegrityError

from sillytherin_agent.db import engine as db
from sillytherin_agent.features.app_settings.models import app_settings
from sillytherin_agent.features.app_settings.repository import SqlAppSettings

# Baseline: a fresh database


@pytest.fixture
def root(tmp_path):
    workspace_root = tmp_path / "workspaces"
    yield workspace_root
    db.close_database(workspace_root)


def test_a_saved_value_reads_back_after_reopening_the_database(root) -> None:
    # Changed: nothing (✅ baseline); close_database() simulates a restart
    # Then: the value is read back unchanged
    SqlAppSettings(root).put("search_provider", "exa")
    db.close_database(root)

    assert SqlAppSettings(root).get("search_provider") == "exa"


def test_a_name_that_was_never_saved_reads_as_none(root) -> None:
    # Changed: (edge) nothing was put
    # Then: None
    assert SqlAppSettings(root).get("search_provider") is None


def test_putting_twice_keeps_one_row_holding_the_second_value(root) -> None:
    # Changed: (edge) put twice for one name
    # Then: one row
    settings = SqlAppSettings(root)
    settings.put("search_provider", "exa")
    settings.put("search_provider", "serpapi")

    with db.database_for(root).connect() as connection:
        rows = connection.execute(app_settings.select()).all()
    assert [(row.name, row.value) for row in rows] == [("search_provider", "serpapi")]


@pytest.mark.parametrize(
    ("name", "value"), [("", "x"), ("n" * 65, "x"), ("ok", "v" * 257)]
)
def test_the_table_refuses_an_empty_or_too_long_name_or_value(
    root, name: str, value: str
) -> None:
    # Changed: ❌ a name or value outside the limits
    # Then: the database refuses the row
    with pytest.raises(IntegrityError), db.database_for(root).begin() as connection:
        connection.execute(insert(app_settings).values(name=name, value=value))
