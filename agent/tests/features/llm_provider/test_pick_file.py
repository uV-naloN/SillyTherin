"""The remembered pick."""

import asyncio
import json
import logging
import os
import stat
import time

import pytest

from sillytherin_agent.features.chat.service.session_init import default_selection
from sillytherin_agent.features.llm_provider.models import ModelSelection
from sillytherin_agent.features.llm_provider.repository import PickFile
from sillytherin_agent.features.llm_provider.service import LlmProviderService
from tests.conftest import override_config
from tests.fakes.app import open_tab, reply_to, selected_model_ids

# Shared setup: the `world` fixture (both providers usable) and a pick file on a tmp_path; workspace "default"


def remembered_after_listing(world, project_id: str = "default"):
    asyncio.run(world.service.catalog())
    return world.service.remembered(project_id)


def test_no_file_means_no_model_selected(provider_app) -> None:
    provider_app.save_keys("openrouter", "openai")
    with open_tab(provider_app.client) as tab:
        ready = tab.receive_json()

    assert selected_model_ids(ready) == []
    assert provider_app.llm.remembered("default") is None
    assert default_selection("default", llm=provider_app.llm).model == ""


def test_an_env_model_is_the_initial_pick(
    provider_app, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider_app.save_keys("openrouter", "openai")
    override_config(monkeypatch, model="google/gemma-4-31b-it")
    with open_tab(provider_app.client) as tab:
        ready = tab.receive_json()

    assert selected_model_ids(ready) == ["google/gemma-4-31b-it"]


def test_a_send_writes_the_pick_for_that_workspace(provider_app) -> None:
    provider_app.save_keys("openrouter", "openai")
    with open_tab(provider_app.client) as tab:
        tab.receive_json()
        reply_to(tab, "hi", "openai:gpt-a", "high")

    saved = json.loads(provider_app.picks_path.read_text())
    assert saved["workspaces"]["default"] == {"model": "openai:gpt-a", "effort": "high"}


def test_a_second_browser_starts_on_the_same_pick(provider_app) -> None:
    provider_app.save_keys("openrouter", "openai")
    with open_tab(provider_app.client) as first:
        first.receive_json()
        reply_to(first, "hi", "openai:gpt-a", "high")
    with open_tab(provider_app.client) as second:
        ready = second.receive_json()

    assert selected_model_ids(ready) == ["openai:gpt-a"]
    effort = next(picker for picker in ready["pickers"] if picker["id"] == "effort")
    assert [option["id"] for option in effort["options"] if option["selected"]] == [
        "high"
    ]


def test_the_pick_survives_a_restart(provider_app) -> None:
    provider_app.save_keys("openrouter", "openai")
    with open_tab(provider_app.client) as tab:
        tab.receive_json()
        reply_to(tab, "hi", "openai:gpt-a", "high")

    restarted = LlmProviderService(
        provider_app.keys, provider_app.llm._specs, PickFile(provider_app.picks_path)
    )
    asyncio.run(restarted.catalog())

    assert restarted.remembered("default") == ModelSelection("openai:gpt-a", "high")


def test_the_file_is_owner_only_and_replaced_atomically(pick_file: PickFile) -> None:
    pick_file.save("default", ModelSelection("openai:gpt-a", "high"))
    pick_file.save(
        "default", ModelSelection("openai:gpt-b", "low")
    )  # a second save replaces the first in one move

    assert stat.S_IMODE(pick_file.path.stat().st_mode) == 0o600
    assert [entry.name for entry in pick_file.path.parent.iterdir()] == [
        pick_file.path.name
    ]  # no temp file left
    assert pick_file.load() == {"default": ModelSelection("openai:gpt-b", "low")}


def test_another_workspace_has_its_own_pick(pick_file: PickFile) -> None:
    pick_file.save("default", ModelSelection("openai:gpt-a", "high"))

    assert "other" not in pick_file.load()


def test_a_remembered_model_that_is_not_offered_leaves_nothing_selected(world) -> None:
    world.save_keys("openrouter", "openai")
    world.service.remember("default", ModelSelection("openai:gpt-gone", "high"))

    assert remembered_after_listing(world) is None
    assert (
        world.service._picks.load()["default"].model == "openai:gpt-gone"
    )  # kept: it comes back with its provider


def test_a_remembered_model_of_a_provider_without_a_key_leaves_nothing_selected(
    world,
) -> None:
    world.save_keys("openrouter", "openai")
    world.service.remember("default", ModelSelection("openai:gpt-a", "high"))
    assert remembered_after_listing(world) == ModelSelection("openai:gpt-a", "high")
    requests_before = len(world.openai.requests)

    asyncio.run(world.keys.remove("openai"))
    world.service.invalidate("openai")

    assert remembered_after_listing(world) is None
    assert len(world.openai.requests) == requests_before


def test_a_corrupt_file_is_treated_as_empty(pick_file: PickFile) -> None:
    pick_file.path.write_text("{not json")

    assert pick_file.load() == {}
    pick_file.save(
        "default", ModelSelection("openai:gpt-a", "high")
    )  # the next save writes a valid file again
    assert pick_file.load() == {"default": ModelSelection("openai:gpt-a", "high")}


def test_a_bad_entry_is_ignored_and_the_rest_kept(pick_file: PickFile) -> None:
    good = {"model": "openai:gpt-a", "effort": "high"}
    pick_file.path.write_text(
        json.dumps(
            {
                "version": 1,
                "workspaces": {
                    "bad": {"model": 5, "effort": "high"},
                    "../x": good,
                    "a" * 41: good,
                    "kept": good,
                },
            }
        )
    )

    assert pick_file.load() == {"kept": ModelSelection("openai:gpt-a", "high")}


def test_an_unwritable_folder_does_not_stop_the_send(
    world, caplog: pytest.LogCaptureFixture
) -> None:
    folder = world.service._picks.path.parent
    folder.chmod(0o500)
    try:
        with caplog.at_level(logging.WARNING):
            world.service.remember(
                "default", ModelSelection("openai:secret-model-name", "high")
            )
    finally:
        folder.chmod(0o700)

    assert "Couldn't save the model pick" in caplog.text
    assert "secret-model-name" not in caplog.text


def test_the_same_pick_does_not_rewrite_the_file(world) -> None:
    world.service.remember("default", ModelSelection("openai:gpt-a", "high"))
    path = world.service._picks.path
    os.utime(path, ns=(1_000_000_000, 1_000_000_000))
    before = path.stat().st_mtime_ns

    time.sleep(0.01)
    world.service.remember("default", ModelSelection("openai:gpt-a", "high"))

    assert path.stat().st_mtime_ns == before


def test_an_env_model_is_ignored_when_a_pick_exists(
    provider_app, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider_app.save_keys("openrouter", "openai")
    provider_app.llm.remember("default", ModelSelection("openai:gpt-a", "default"))
    override_config(monkeypatch, model="google/gemma-4-31b-it")
    with open_tab(provider_app.client) as tab:
        ready = tab.receive_json()

    assert selected_model_ids(ready) == ["openai:gpt-a"]
