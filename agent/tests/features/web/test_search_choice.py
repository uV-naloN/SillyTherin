"""Group 1 — the choice is stored (AC1, AC3, AC9)."""

import pytest
from sqlalchemy.exc import OperationalError

from sillytherin_agent.db import engine as db
from sillytherin_agent.features.app_settings.models import app_settings
from sillytherin_agent.features.app_settings.repository import SqlAppSettings
from sillytherin_agent.features.app_settings.service import AppSettings
from sillytherin_agent.features.web.constants import SETTING_NAME
from sillytherin_agent.features.web.exceptions import SearchProblem
from sillytherin_agent.features.web.service import SearchService

# Baseline: a fresh database


def test_no_choice_means_duckduckgo(search) -> None:
    # Changed: nothing (✅ baseline)
    # Then: chosen() is "duckduckgo"
    assert search.chosen() == "duckduckgo"


def test_a_choice_survives_a_restart_and_applies_in_every_workspace(
    root, search, keys
) -> None:
    # Changed: (✅) choose exa, close_database()
    # Then: a new service still says "exa" (AC3); the choice has no workspace in it
    search.choose("exa")
    db.close_database(root)

    assert (
        SearchService(AppSettings(SqlAppSettings(root)), keys, lambda: 5).chosen()
        == "exa"
    )


def test_choosing_duckduckgo_again_replaces_exa(root, search) -> None:
    # Changed: (✅) choose exa, then duckduckgo
    # Then: one row, "duckduckgo" (AC9)
    search.choose("exa")
    search.choose("duckduckgo")

    with db.database_for(root).connect() as connection:
        rows = connection.execute(app_settings.select()).all()
    assert [(row.name, row.value) for row in rows] == [(SETTING_NAME, "duckduckgo")]


def test_unknown_provider_is_refused(root, search) -> None:
    # Changed: ❌1 "bing"
    # Then: BAD_PAYLOAD; nothing saved
    with pytest.raises(SearchProblem) as refused:
        search.choose("bing")

    assert refused.value.code == "BAD_PAYLOAD"
    assert SqlAppSettings(root).get(SETTING_NAME) is None


def test_an_unknown_stored_value_reads_as_duckduckgo(settings, search) -> None:
    # Changed: ❌2 a hand-written "foo" row
    # Then: chosen() is "duckduckgo"
    settings.put(SETTING_NAME, "foo")

    assert search.chosen() == "duckduckgo"


def test_failed_write_keeps_the_old_choice(
    search, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Changed: ❌3 a read-only database
    # Then: WRITE_FAILED; the old choice stays
    search.choose("exa")

    def refuse(self, name: str, value: str) -> None:
        raise OperationalError(
            "write", {}, Exception("attempt to write a readonly database")
        )

    monkeypatch.setattr(SqlAppSettings, "put", refuse)
    with pytest.raises(SearchProblem) as failed:
        search.choose("serpapi")

    assert (failed.value.code, failed.value.message) == (
        "WRITE_FAILED",
        "Couldn't save the choice. Try again.",
    )
    assert search.chosen() == "exa"
