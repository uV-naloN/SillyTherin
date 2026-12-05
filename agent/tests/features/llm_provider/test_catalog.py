"""The model list."""

import asyncio

import pytest

from sillytherin_agent.agent import catalog as engine_catalog

# Shared setup: the `world` fixture (conftest) with fake_openrouter's 2 models and fake_openai's gpt-a, gpt-b; both keys saved by each test


def build(world):
    return asyncio.run(world.service.catalog())


def labels(groups) -> list[str]:
    return [group.label for group in groups]


def openai_models(world) -> list[str]:
    return [
        request.path
        for request in world.openai.requests
        if request.path.endswith("/models")
    ]


def test_groups_are_openrouter_first_then_openai(world) -> None:
    world.save_keys("openai", "openrouter")

    assert labels(build(world)) == ["OpenRouter", "OpenAI API"]


def test_openrouter_ids_stay_bare_and_openai_ids_are_prefixed(world) -> None:
    world.save_keys("openrouter", "openai")

    openrouter, openai = build(world)

    assert list(openrouter.models) == [
        "anthropic/claude-sonnet-4.5",
        "google/gemma-4-31b-it",
    ]
    assert list(openai.models) == ["openai:gpt-a", "openai:gpt-b"]


def test_a_saved_key_adds_the_group_without_a_restart(world) -> None:
    world.save_keys("openrouter")
    assert labels(build(world)) == ["OpenRouter"]

    world.save_keys("openai")
    world.service.invalidate("openai")

    assert labels(build(world)) == ["OpenRouter", "OpenAI API"]


def test_the_list_is_fetched_once_per_run(world) -> None:
    world.save_keys("openrouter", "openai")

    build(world)
    build(world)

    assert openai_models(world) == ["/v1/models"]


def test_every_listed_model_is_shown(world) -> None:
    world.save_keys("openai")
    world.openai.models = ["gpt-a", "text-embedding-x", "whisper-x"]

    [openai] = build(world)

    assert list(openai.models) == [
        "openai:gpt-a",
        "openai:text-embedding-x",
        "openai:whisper-x",
    ]


def test_no_keys_means_an_empty_list(world) -> None:
    assert build(world) == []
    assert world.openrouter.requests == [] and world.openai.requests == []


def test_no_openai_key_means_no_group_no_request_and_no_note(world) -> None:
    world.save_keys("openrouter")

    assert labels(build(world)) == ["OpenRouter"]
    assert world.openai.requests == []
    assert world.service.notes() == []


def test_a_rejected_key_omits_the_group_and_is_not_cached(world) -> None:
    world.save_keys("openrouter", "openai")
    world.openai.status = 401

    assert labels(build(world)) == ["OpenRouter"]
    [note] = world.service.notes()
    assert note.group == "OpenAI API" and "Settings → Providers" in note.text
    from tests.conftest import FAKE_OPENAI_KEY

    assert FAKE_OPENAI_KEY not in note.text

    world.openai.status = 200
    assert labels(build(world)) == ["OpenRouter", "OpenAI API"]
    assert world.service.notes() == []
    assert len(openai_models(world)) == 2  # the failure was not remembered


def test_a_provider_timeout_still_returns_the_openrouter_group(
    world, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.save_keys("openrouter", "openai")
    monkeypatch.setattr(engine_catalog, "PROVIDER_LIST_TIMEOUT_SECONDS", 0.2)
    world.openai.hang_seconds = 0.6

    assert labels(build(world)) == ["OpenRouter"]
    assert [note.group for note in world.service.notes()] == ["OpenAI API"]


def test_a_removed_key_removes_the_group(world) -> None:
    world.save_keys("openrouter", "openai")
    assert labels(build(world)) == ["OpenRouter", "OpenAI API"]

    asyncio.run(world.keys.remove("openai"))
    world.service.invalidate("openai")

    assert labels(build(world)) == ["OpenRouter"]


def test_ids_with_odd_characters_are_dropped(world) -> None:
    world.save_keys("openai")
    world.openai.models = ["gpt-a", "a b<script>"]

    [openai] = build(world)

    assert list(openai.models) == ["openai:gpt-a"]


def test_an_oversized_list_body_is_refused(world) -> None:
    world.save_keys("openrouter", "openai")
    world.openai.raw_models = (
        b'{"data": [' + b'{"id": "x"},' * 250_000 + b'{"id": "y"}]}'
    )

    assert labels(build(world)) == ["OpenRouter"]
    world.openai.raw_models = None
    assert labels(build(world)) == ["OpenRouter", "OpenAI API"]  # not cached


def test_no_openrouter_key_means_no_openrouter_group(world) -> None:
    world.save_keys("openai")

    assert labels(build(world)) == ["OpenAI API"]
    assert world.openrouter.requests == []
