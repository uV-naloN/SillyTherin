"""Group 1 — the provider_keys table (AC4)."""

import pytest
from sqlalchemy import insert
from sqlalchemy.exc import IntegrityError

from sillytherin_agent.db import engine as db
from sillytherin_agent.features.provider_keys.models import provider_keys
from sillytherin_agent.features.provider_keys.repository import SqlProviderKeys
from tests.features.provider_keys.conftest import FIRST_KEY, NOW, SECOND_KEY

# Baseline: Given a fresh workspace database


def test_saved_key_reads_back_after_reopening_the_database(root, repository) -> None:
    # Changed: nothing (✅ baseline); close_database() simulates a restart
    # Then: the key saved for a provider is read back unchanged
    repository.put("groq", FIRST_KEY)
    db.close_database(root)

    assert SqlProviderKeys(root, lambda: NOW).saved_keys() == {"groq": FIRST_KEY}


def test_replacing_keeps_one_row_per_provider(root, repository) -> None:
    # Changed: (edge) put twice for one provider
    # Then: one row, holding the second key
    repository.put("groq", FIRST_KEY)
    repository.put("groq", SECOND_KEY)

    with db.database_for(root).connect() as connection:
        rows = connection.execute(provider_keys.select()).all()
    assert [(row.provider, row.api_key) for row in rows] == [("groq", SECOND_KEY)]


def test_removing_clears_the_key_and_keeps_the_import_mark(root, repository) -> None:
    # Changed: (edge) clear after the .env import was marked
    # Then: api_key is NULL and the import mark is still set
    repository.put("openrouter", FIRST_KEY)
    repository.mark_env_import_done()
    repository.clear("openrouter")

    assert repository.saved_keys() == {}
    assert repository.env_import_done() is True


def test_empty_key_is_refused_by_the_database(root, repository) -> None:
    # Changed: ❌1 direct insert of an empty key
    # Then: IntegrityError and no row (the CHECK backs the rules)
    with pytest.raises(IntegrityError), db.database_for(root).begin() as connection:
        connection.execute(insert(provider_keys).values(provider="groq", api_key=""))

    assert repository.saved_keys() == {}


def test_key_over_512_is_refused_by_the_database(root, repository) -> None:
    # Changed: ❌2 a 513-character key
    # Then: IntegrityError and no row
    with pytest.raises(IntegrityError), db.database_for(root).begin() as connection:
        connection.execute(
            insert(provider_keys).values(provider="groq", api_key="k" * 513)
        )

    assert repository.saved_keys() == {}


def test_rows_for_unknown_providers_are_ignored_when_listing(root, repository) -> None:
    # Changed: ❌3 a hand-inserted row for "foo"
    # Then: saved_keys() lists only the five known providers
    with db.database_for(root).begin() as connection:
        connection.execute(
            insert(provider_keys).values(provider="foo", api_key=FIRST_KEY)
        )
    repository.put("exa", SECOND_KEY)

    assert repository.saved_keys() == {"exa": SECOND_KEY}
