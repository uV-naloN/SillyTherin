"""Group S — keys never leak (AC11)."""

import asyncio
import logging

import httpx
import pytest
from starlette.websockets import WebSocketDisconnect

from sillytherin_agent.features.web.exceptions import SearchProblem
from sillytherin_agent.features.web.tools import web_search
from tests.fakes.tool_calls import (
    call_tool,
    call_tool_output,
    failure_text,
    fake_services,
)
from tests.features.web.conftest import EXA_KEY, SERPAPI_KEY, save_key

# Baseline: Exa and SerpApi keys saved, SerpApi chosen


@pytest.fixture
def keyed(search, keys):
    save_key(keys, "exa", EXA_KEY)
    save_key(keys, "serpapi", SERPAPI_KEY)
    search.choose("serpapi")
    return search


def test_s1_serpapi_key_is_in_no_log_line_even_at_debug(
    keyed, caplog: pytest.LogCaptureFixture
) -> None:
    # Changed: a search with httpx logging at INFO and caplog at DEBUG
    # Then: no log line contains the key or the request address; the log level is put back
    httpx_logger = logging.getLogger("httpx")
    httpx_logger.setLevel(logging.INFO)
    caplog.set_level(logging.DEBUG)

    asyncio.run(keyed.search("iris"))

    assert (
        SERPAPI_KEY not in caplog.text
        and "api_key" not in caplog.text
        and "serpapi.com" not in caplog.text
    )
    assert httpx_logger.level == logging.INFO


FAILURES = [
    httpx.Response(status, json={"error": f"{EXA_KEY} {SERPAPI_KEY}"})
    for status in (401, 402, 403, 429, 500)
] + [
    httpx.Response(200, text=f"{EXA_KEY} {SERPAPI_KEY}"),
    httpx.ReadTimeout(f"{EXA_KEY} https://serpapi.com/search?api_key={SERPAPI_KEY}"),
]


@pytest.mark.parametrize("provider", ["exa", "serpapi"])
def test_s2_error_texts_never_contain_a_key_or_url(
    keyed, vendors, provider: str
) -> None:
    # Changed: every failure of every client
    # Then: the message has neither a key nor an address
    keyed.choose(provider)
    for failure in FAILURES:
        setattr(vendors, provider, failure)
        with pytest.raises(SearchProblem) as problem:
            asyncio.run(keyed.search("iris"))
        text = (
            problem.value.message
            + repr(problem.value)
            + str(problem.value.__cause__)
            + str(problem.value.__context__)
        )
        assert EXA_KEY not in text and SERPAPI_KEY not in text
        assert (
            "api_key" not in text and "exa.ai" not in text and "serpapi.com" not in text
        )


def test_s3_key_is_in_no_chat_trace_or_event_after_a_search(keyed, vendors) -> None:
    # Changed: the tool the model calls, on success and on failure
    # Then: what reaches the chat, the trace and the page (model text, step text, failure text) has no key
    services = fake_services(search=keyed)
    model_text, step_text = asyncio.run(
        call_tool_output(web_search.web_search, {"query": "iris"}, services)
    )
    vendors.serpapi = httpx.Response(401, json={"error": SERPAPI_KEY})
    failure = asyncio.run(call_tool(web_search.web_search, {"query": "iris"}, services))

    assert (
        failure_text(failure)
        == "SerpApi rejected the key. Check it in Settings → Tools."
    )
    shown = model_text + step_text + failure.content
    assert SERPAPI_KEY not in shown and EXA_KEY not in shown


def test_s4_foreign_origin_cannot_change_the_search_provider(client, services) -> None:
    # Changed: a socket from another origin tries to open and send ws_set
    # Then: the guard refuses it and the choice stays DuckDuckGo
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect(
            "/ws/chat",
            headers={"origin": "https://evil.example", "host": "127.0.0.1:8000"},
        ) as tab,
    ):
        tab.send_json(
            {
                "type": "panel.action",
                "request_id": "r1",
                "name": "ws_set",
                "payload": {"provider": "exa"},
            }
        )
        tab.receive_json()

    assert services.actions.search.chosen() == "duckduckgo"


def test_s5_the_vendor_addresses_are_the_only_ones_called(keyed, vendors) -> None:
    # Changed: every client run
    # Then: only api.exa.ai/search and serpapi.com/search are requested
    for provider in ("exa", "serpapi"):
        keyed.choose(provider)
        asyncio.run(keyed.search("https://169.254.169.254/latest ../../etc"))

    called = {
        f"{request.url.scheme}://{request.url.host}{request.url.path}"
        for request in vendors.requests
    }
    assert called == {"https://api.exa.ai/search", "https://serpapi.com/search"}
