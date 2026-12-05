"""Group 3 — the service (AC1–AC7, SEC8, SEC10)."""

import asyncio

import pytest
from sqlalchemy.exc import OperationalError

from sillytherin_agent.db import engine as db
from sillytherin_agent.features.provider_keys.constants import PROVIDER_IDS
from sillytherin_agent.features.provider_keys.exceptions import KeyProblem
from sillytherin_agent.features.provider_keys.repository import SqlProviderKeys
from sillytherin_agent.features.provider_keys.service import ProviderKeyService
from tests.features.provider_keys.conftest import (
    FIRST_KEY,
    NOW,
    SECOND_KEY,
    mask_of,
    sync,
)

# Baseline: a fresh database and no .env key


def test_every_provider_starts_with_no_key(service) -> None:
    # Changed: nothing (✅ baseline)
    # Then: five rows in page order, all masked=None (AC1)
    rows = service.statuses()

    assert [row.provider for row in rows] == list(PROVIDER_IDS)
    assert [row.masked for row in rows] == [None] * 5


@sync
async def test_saving_shows_the_masked_key(service) -> None:
    # Changed: (✅) save groq "fake-key-a1b2"
    # Then: the groq row shows "••••a1b2" (AC2)
    rows = await service.save("groq", FIRST_KEY)

    assert mask_of(rows, "groq") == "••••a1b2"
    assert mask_of(rows, "exa") is None


@sync
async def test_the_key_is_still_there_after_a_restart(root, service) -> None:
    # Changed: (✅) close_database() then a new service
    # Then: the same mask and key_for (AC4)
    await service.save("groq", FIRST_KEY)
    db.close_database(root)
    restarted = ProviderKeyService(SqlProviderKeys(root, lambda: NOW))

    assert mask_of(restarted.statuses(), "groq") == "••••a1b2"
    assert restarted.key_for("groq") == FIRST_KEY


@sync
async def test_replacing_changes_the_shown_and_used_key(service) -> None:
    # Changed: (✅) save a second key
    # Then: the mask and key_for follow the new key (AC5)
    await service.save("groq", FIRST_KEY)
    rows = await service.save("groq", SECOND_KEY)

    assert mask_of(rows, "groq") == "••••c3d4"
    assert service.key_for("groq") == SECOND_KEY


@sync
async def test_removing_shows_no_key_saved_and_key_for_returns_nothing(service) -> None:
    # Changed: (✅) remove a saved key
    # Then: masked=None and key_for is None (AC6)
    await service.save("groq", FIRST_KEY)
    rows = await service.remove("groq")

    assert mask_of(rows, "groq") is None
    assert service.key_for("groq") is None


@sync
async def test_key_for_returns_the_saved_key(service) -> None:
    # Changed: (✅) a saved openrouter key
    # Then: the full key, for server use only
    await service.save("openrouter", FIRST_KEY)

    assert service.key_for("openrouter") == FIRST_KEY


@sync
async def test_empty_save_changes_nothing(service) -> None:
    # Changed: ❌1 key "  "
    # Then: EMPTY_KEY; rows unchanged (AC7)
    await service.save("groq", FIRST_KEY)
    with pytest.raises(KeyProblem) as problem:
        await service.save("groq", "  ")

    assert problem.value.code == "EMPTY_KEY"
    assert service.key_for("groq") == FIRST_KEY


@sync
async def test_failed_write_changes_nothing_and_says_so(
    service, repository, monkeypatch
) -> None:
    # Changed: ❌2 the database is read-only
    # Then: WRITE_FAILED; the old key is still shown and used (SEC10)
    await service.save("groq", FIRST_KEY)

    def locked(_provider: str, _key: str) -> None:
        raise OperationalError(
            "INSERT", {}, Exception("attempt to write a readonly database")
        )

    monkeypatch.setattr(repository, "put", locked)
    with pytest.raises(KeyProblem) as problem:
        await service.save("groq", SECOND_KEY)

    assert problem.value.code == "WRITE_FAILED"
    assert SECOND_KEY not in problem.value.message
    assert service.key_for("groq") == FIRST_KEY


@sync
async def test_removing_when_nothing_is_saved_is_harmless(service) -> None:
    # Changed: ❌3 remove with no key
    # Then: rows unchanged, no error
    rows = await service.remove("groq")

    assert [row.masked for row in rows] == [None] * 5


@sync
async def test_two_saves_at_once_end_with_both_keys(service) -> None:
    # Changed: ❌4 two providers saved concurrently
    # Then: both rows saved (SEC8)
    await asyncio.gather(
        service.save("groq", FIRST_KEY), service.save("exa", SECOND_KEY)
    )

    assert (service.key_for("groq"), service.key_for("exa")) == (FIRST_KEY, SECOND_KEY)
