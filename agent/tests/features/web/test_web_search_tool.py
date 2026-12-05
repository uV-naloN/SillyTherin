"""The web_search tool: the hits for the model, the step text with an optional note, and a provider problem as a plain failure."""

import asyncio
import json

from sillytherin_agent.features.web.exceptions import SearchProblem
from sillytherin_agent.features.web.tools import web_search
from tests.fakes.tool_calls import (
    FakeSearch,
    call_tool,
    call_tool_output,
    failure_text,
    fake_services,
)

HIT = {"title": "Iris", "url": "https://example.org", "snippet": "x"}


def test_the_model_gets_the_hits_and_the_step_a_link_list() -> None:
    # Then: JSON for the model, "- [title](url)" for the step (AC10)
    model_text, step_text = asyncio.run(
        call_tool_output(
            web_search.web_search,
            {"query": "iris"},
            fake_services(search=FakeSearch([HIT])),
        )
    )

    assert json.loads(model_text) == [HIT]
    assert step_text == "- [Iris](https://example.org)"


def test_a_note_starts_the_step_text_but_not_the_model_text() -> None:
    # Changed: the service used DuckDuckGo because the key is missing
    # Then: the step starts with the note (AC7)
    note = "Exa key missing, used DuckDuckGo. Add it in Settings → Tools."
    model_text, step_text = asyncio.run(
        call_tool_output(
            web_search.web_search,
            {"query": "iris"},
            fake_services(search=FakeSearch([HIT], note=note)),
        )
    )

    assert step_text.startswith(f"{note}\n\n- [Iris]")
    assert note not in model_text


def test_a_search_problem_is_a_plain_failure_naming_the_provider() -> None:
    # Changed: the provider rejected the key
    # Then: the tool fails with the message (AC8)
    problem = SearchProblem("Exa rejected the key. Check it in Settings → Tools.")
    message = asyncio.run(
        call_tool(
            web_search.web_search,
            {"query": "iris"},
            fake_services(search=FakeSearch(error=problem)),
        )
    )

    assert (
        failure_text(message) == "Exa rejected the key. Check it in Settings → Tools."
    )


def test_no_hits_say_no_results() -> None:
    # Changed: (edge) an empty list
    # Then: "No results."
    _model_text, step_text = asyncio.run(
        call_tool_output(
            web_search.web_search,
            {"query": "iris"},
            fake_services(search=FakeSearch([])),
        )
    )

    assert step_text == "No results."
