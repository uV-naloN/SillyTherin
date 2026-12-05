"""Thinking and tools on every model."""

import asyncio

from sillytherin_agent.features.chat.rules import build_setting_switches, reasoning_body
from sillytherin_agent.features.chat.service.session_init import (
    abilities_of,
    picker_choices,
)
from sillytherin_agent.features.kaggle.models import KaggleAccountStatus

# Shared setup, to be built as fixtures: an OpenAI model id from the fake list


def test_every_openai_model_offers_tools_and_thinking_switches(world) -> None:
    world.save_keys("openai")
    asyncio.run(world.service.catalog())

    params = asyncio.run(abilities_of("openai:gpt-a", world.service))
    switches = {
        switch.id: switch
        for switch in build_setting_switches(
            params, kaggle=KaggleAccountStatus("disconnected")
        )
    }

    assert (
        not switches["web_search"].disabled
        and not switches["notebook"].disabled
        and not switches["show_thinking"].disabled
    )


def test_effort_maps_to_openai_reasoning_effort() -> None:
    body = reasoning_body("high", True, True, kind="openai-compatible")

    assert body == {"reasoning_effort": "high"}
    assert "reasoning" not in body


def test_effort_levels_are_offered_for_every_openai_model(world) -> None:
    world.save_keys("openai")

    choices = asyncio.run(picker_choices(world.service))

    assert (
        choices.model_effort_levels["openai:gpt-a"]
        and choices.model_effort_levels["openai:gpt-b"]
    )


def test_off_sends_no_field() -> None:
    assert reasoning_body("off", True, True, kind="openai-compatible") == {}


def test_openrouter_models_keep_their_catalog_abilities(world) -> None:
    world.save_keys(
        "openrouter"
    )  # the fake lists models without any supported parameters
    asyncio.run(world.service.catalog())

    params = asyncio.run(abilities_of("google/gemma-4-31b-it", world.service))
    switches = {
        switch.id: switch
        for switch in build_setting_switches(
            params, kaggle=KaggleAccountStatus("disconnected")
        )
    }

    assert params == set()
    assert switches["web_search"].disabled and switches["show_thinking"].disabled
