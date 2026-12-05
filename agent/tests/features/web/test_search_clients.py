"""Group 3 — the Exa and SerpApi clients and the service's failures (AC4, AC5, AC8). Vendor answers are faked with httpx.MockTransport."""

import asyncio

import httpx
import pytest

from sillytherin_agent.features.web.clients.exa import search_exa
from sillytherin_agent.features.web.clients.serpapi import search_serpapi
from sillytherin_agent.features.web.exceptions import SearchProblem
from tests.features.web.conftest import (
    EXA_KEY,
    SERPAPI_KEY,
    exa_body,
    save_key,
    serpapi_body,
)

# Baseline: fake vendor answers, fake keys


def call_exa(vendors, limit: int = 5):
    async def go():
        async with vendors.client() as http:
            return await search_exa(http, EXA_KEY, "iris", limit)

    return asyncio.run(go())


def call_serpapi(vendors, limit: int = 5):
    async def go():
        async with vendors.client() as http:
            return await search_serpapi(http, SERPAPI_KEY, "iris", limit)

    return asyncio.run(go())


def problem_of(call, vendors) -> SearchProblem:
    with pytest.raises(SearchProblem) as problem:
        call(vendors)
    return problem.value


def test_exa_hits_become_title_url_snippet(vendors) -> None:
    # Changed: nothing (✅ baseline)
    # Then: [{title, url, snippet}] from Exa's results; the key goes in a header, the query in the body
    hits = call_exa(vendors)

    assert hits[0] == {
        "title": "Exa 0",
        "url": "https://exa.example/0",
        "snippet": "A snippet from Exa",
    }
    request = vendors.requests[0]
    assert (str(request.url), request.headers["x-api-key"]) == (
        "https://api.exa.ai/search",
        EXA_KEY,
    )
    assert (
        vendors.sent_json()["query"] == "iris"
        and vendors.sent_json()["numResults"] == 5
    )


def test_serpapi_hits_become_title_url_snippet(vendors) -> None:
    # Changed: (✅) SerpApi organic_results
    # Then: [{title, url: link, snippet}]
    hits = call_serpapi(vendors)

    assert hits[0] == {
        "title": "Serp 0",
        "url": "https://serp.example/0",
        "snippet": "A snippet",
    }
    params = vendors.requests[0].url.params
    assert (params["engine"], params["q"], params["api_key"]) == (
        "google",
        "iris",
        SERPAPI_KEY,
    )


def test_results_are_limited_to_max_results(vendors) -> None:
    # Changed: (✅) the vendor returns more than the limit
    # Then: only `limit` hits are returned
    vendors.exa = httpx.Response(200, json=exa_body(10))
    vendors.serpapi = httpx.Response(200, json=serpapi_body(10))

    assert len(call_exa(vendors, limit=3)) == 3
    assert len(call_serpapi(vendors, limit=3)) == 3


def test_exa_hit_without_text_has_an_empty_snippet(vendors) -> None:
    # Changed: (edge) a hit with no text
    # Then: snippet is empty, the hit is kept
    vendors.exa = httpx.Response(200, json=exa_body(1, text=None))

    assert call_exa(vendors) == [
        {"title": "Exa 0", "url": "https://exa.example/0", "snippet": ""}
    ]


def test_fewer_hits_than_the_limit_is_fine(vendors) -> None:
    # Changed: (edge) 2 hits, limit 5
    # Then: 2 hits
    assert len(call_exa(vendors, limit=5)) == 2
    assert len(call_serpapi(vendors, limit=5)) == 2


def test_a_search_with_no_results_is_an_empty_list(vendors) -> None:
    # Changed: (edge) SerpApi's own "no results" answer
    # Then: an empty list, not an error
    vendors.serpapi = httpx.Response(
        200, json={"error": "Google hasn't returned any results for this query."}
    )

    assert call_serpapi(vendors) == []


def test_exa_401_says_the_key_was_rejected(vendors) -> None:
    # Changed: ❌1 HTTP 401
    # Then: the rejected-key text; no key in it
    vendors.exa = httpx.Response(401, json={"error": EXA_KEY})

    message = problem_of(call_exa, vendors).message

    assert message == "Exa rejected the key. Check it in Settings → Tools."
    assert EXA_KEY not in message


def test_serpapi_403_says_the_key_was_rejected(vendors) -> None:
    # Changed: ❌2 HTTP 403
    # Then: the same for SerpApi
    vendors.serpapi = httpx.Response(403)

    assert (
        problem_of(call_serpapi, vendors).message
        == "SerpApi rejected the key. Check it in Settings → Tools."
    )


@pytest.mark.parametrize("status", [402, 429])
def test_429_says_the_limit_is_used_up(vendors, status: int) -> None:
    # Changed: ❌3 HTTP 429 and 402
    # Then: a message naming the provider
    vendors.exa = vendors.serpapi = httpx.Response(status)

    assert problem_of(call_exa, vendors).message == "Exa says the limit is used up."
    assert (
        problem_of(call_serpapi, vendors).message
        == "SerpApi says the limit is used up."
    )


def test_timeout_says_not_reachable(vendors) -> None:
    # Changed: ❌4 a timeout
    # Then: "Exa isn't reachable right now."
    vendors.exa = httpx.ReadTimeout("slow")
    vendors.serpapi = httpx.ConnectError("down")

    assert problem_of(call_exa, vendors).message == "Exa isn't reachable right now."
    assert (
        problem_of(call_serpapi, vendors).message
        == "SerpApi isn't reachable right now."
    )


def test_a_5xx_says_not_reachable(vendors) -> None:
    # Changed: ❌5 HTTP 500
    # Then: the same message
    vendors.exa = vendors.serpapi = httpx.Response(500)

    assert problem_of(call_exa, vendors).message == "Exa isn't reachable right now."
    assert (
        problem_of(call_serpapi, vendors).message
        == "SerpApi isn't reachable right now."
    )


def test_a_broken_body_says_unexpected_answer(vendors) -> None:
    # Changed: ❌6 a non-JSON body, and JSON of the wrong shape
    # Then: a plain message; the body is not quoted
    vendors.exa = httpx.Response(200, text="<html>SECRET-BODY</html>")
    vendors.serpapi = httpx.Response(200, json=["not", "a", "dict"])

    for call in (call_exa, call_serpapi):
        message = problem_of(call, vendors).message
        assert "couldn't read" in message and "SECRET-BODY" not in message


def test_a_failing_exa_with_a_key_never_falls_back(
    search, keys, vendors, duckduckgo
) -> None:
    # Changed: ❌7 Exa rejects a saved key
    # Then: the failure message; DuckDuckGo not called (AC8, R2)
    save_key(keys, "exa", EXA_KEY)
    search.choose("exa")
    vendors.exa = httpx.Response(401)

    with pytest.raises(SearchProblem) as problem:
        asyncio.run(search.search("iris"))

    assert (
        problem.value.message == "Exa rejected the key. Check it in Settings → Tools."
    )
    assert duckduckgo.calls == []
