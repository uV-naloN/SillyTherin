"""Group 4 — the .env key is brought in once (AC9, AC11, SEC11)."""

import logging

from sillytherin_agent.db import engine as db
from sillytherin_agent.features.provider_keys.repository import SqlProviderKeys
from sillytherin_agent.features.provider_keys.service import ProviderKeyService
from tests.features.provider_keys.conftest import FIRST_KEY, NOW, mask_of, sync

# Baseline: a fresh database and .env with OPENROUTER_API_KEY=fake-env-key-9z8y
ENV_KEY = "fake-env-key-9z8y"


def restart(root) -> ProviderKeyService:
    db.close_database(root)
    return ProviderKeyService(SqlProviderKeys(root, lambda: NOW))


def test_env_key_is_brought_in_on_first_start(service) -> None:
    # Changed: nothing (✅ baseline)
    # Then: the row shows "••••9z8y" and key_for returns it (AC9)
    service.import_env_key_once(ENV_KEY)

    assert mask_of(service.statuses(), "openrouter") == "••••9z8y"
    assert service.key_for("openrouter") == ENV_KEY


def test_env_key_is_trimmed_when_brought_in(service) -> None:
    # Changed: (edge) the .env value has spaces around it
    # Then: saved without the spaces
    service.import_env_key_once(f"  {ENV_KEY} ")

    assert service.key_for("openrouter") == ENV_KEY


@sync
async def test_a_removed_key_does_not_come_back_after_a_restart(root, service) -> None:
    # Changed: ❌1 import, Remove, restart with .env unchanged
    # Then: "No key saved" (AC6 + AC11)
    service.import_env_key_once(ENV_KEY)
    await service.remove("openrouter")
    restarted = restart(root)
    restarted.import_env_key_once(ENV_KEY)

    assert mask_of(restarted.statuses(), "openrouter") is None


@sync
async def test_a_key_saved_in_the_app_is_not_overwritten(service) -> None:
    # Changed: ❌2 an app key saved before the first import
    # Then: the app key is kept; the import is marked done
    await service.save("openrouter", FIRST_KEY)
    service.import_env_key_once(ENV_KEY)

    assert service.key_for("openrouter") == FIRST_KEY
    assert service._repository.env_import_done() is True


def test_the_placeholder_is_not_brought_in(service) -> None:
    # Changed: ❌3 .env holds "your-key-here"
    # Then: "No key saved"
    service.import_env_key_once("your-key-here")

    assert mask_of(service.statuses(), "openrouter") is None


def test_a_broken_env_key_is_skipped_and_the_app_still_starts(service, caplog) -> None:
    # Changed: ❌4 the .env key has a space inside
    # Then: "No key saved"; a warning in the log without the key
    with caplog.at_level(logging.WARNING):
        service.import_env_key_once("fake env key 9z8y")

    assert mask_of(service.statuses(), "openrouter") is None
    assert "fake env key" not in caplog.text
    assert "9z8y" not in caplog.text


def test_changing_env_after_the_import_changes_nothing(root, service) -> None:
    # Changed: ❌5 a new .env value and a restart
    # Then: the imported key is still used (AC11)
    service.import_env_key_once(ENV_KEY)
    restarted = restart(root)
    restarted.import_env_key_once("brand-new-env-key-1111")

    assert restarted.key_for("openrouter") == ENV_KEY
