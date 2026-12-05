"""Group 2 — the service picks one provider (AC1, AC4–AC9, SEC6)."""

import asyncio

from tests.features.web.conftest import DUCKDUCKGO_HIT, EXA_KEY, SERPAPI_KEY, save_key

# Baseline: fresh database, fake vendor clients, no keys


def run(search, query: str = "iris"):
    return asyncio.run(search.search(query))


def test_duckduckgo_by_default_needs_no_key(search, duckduckgo, vendors) -> None:
    # Changed: nothing (✅ baseline)
    # Then: DuckDuckGo called once; no note (AC1)
    hits, note = run(search)

    assert (hits, note) == ([DUCKDUCKGO_HIT], None)
    assert duckduckgo.calls == [("iris", 5)]
    assert vendors.requests == []


def test_exa_uses_the_saved_exa_key(search, keys, duckduckgo, vendors) -> None:
    # Changed: (✅) choose exa with an Exa key
    # Then: Exa called with that key; DuckDuckGo not called (AC4)
    save_key(keys, "exa", EXA_KEY)
    search.choose("exa")

    hits, note = run(search)

    assert note is None
    assert [hit["title"] for hit in hits] == ["Exa 0", "Exa 1"]
    assert [request.headers["x-api-key"] for request in vendors.requests] == [EXA_KEY]
    assert duckduckgo.calls == []


def test_serpapi_uses_the_saved_serpapi_key(search, keys, duckduckgo, vendors) -> None:
    # Changed: (✅) choose serpapi with a SerpApi key
    # Then: SerpApi called with that key (AC5)
    save_key(keys, "serpapi", SERPAPI_KEY)
    search.choose("serpapi")

    hits, note = run(search)

    assert note is None
    assert [hit["title"] for hit in hits] == ["Serp 0", "Serp 1"]
    assert [request.url.params["api_key"] for request in vendors.requests] == [
        SERPAPI_KEY
    ]
    assert duckduckgo.calls == []


def test_the_next_search_follows_a_changed_choice(
    search, keys, duckduckgo, vendors
) -> None:
    # Changed: (✅) exa, then duckduckgo
    # Then: the next search uses DuckDuckGo (AC9)
    save_key(keys, "exa", EXA_KEY)
    search.choose("exa")
    run(search)
    search.choose("duckduckgo")

    hits, _note = run(search)

    assert hits == [DUCKDUCKGO_HIT]
    assert len(vendors.requests) == 1
    assert len(duckduckgo.calls) == 1


def test_exa_without_a_key_falls_back_to_duckduckgo_with_a_note(
    search, duckduckgo, vendors
) -> None:
    # Changed: ❌1 no Exa key
    # Then: DuckDuckGo called once, Exa not called; the note (AC7)
    search.choose("exa")

    hits, note = run(search)

    assert hits == [DUCKDUCKGO_HIT]
    assert note == "Exa key missing, used DuckDuckGo. Add it in Settings → Tools."
    assert len(duckduckgo.calls) == 1
    assert vendors.requests == []


def test_serpapi_without_a_key_falls_back_to_duckduckgo_with_a_note(
    search, duckduckgo, vendors
) -> None:
    # Changed: ❌2 no SerpApi key
    # Then: same for SerpApi
    search.choose("serpapi")

    hits, note = run(search)

    assert hits == [DUCKDUCKGO_HIT]
    assert note == "SerpApi key missing, used DuckDuckGo. Add it in Settings → Tools."
    assert len(duckduckgo.calls) == 1
    assert vendors.requests == []


def test_a_saved_key_of_another_provider_is_not_used(
    search, keys, duckduckgo, vendors
) -> None:
    # Changed: ❌3 Exa chosen, only a SerpApi key
    # Then: falls back to DuckDuckGo; the SerpApi key is never sent to Exa
    save_key(keys, "serpapi", SERPAPI_KEY)
    search.choose("exa")

    _hits, note = run(search)

    assert note is not None and note.startswith("Exa key missing")
    assert vendors.requests == []
    assert len(duckduckgo.calls) == 1


def test_a_blank_saved_key_counts_as_missing(search, keys, duckduckgo, vendors) -> None:
    # Changed: ❌4 the key was removed
    # Then: falls back with the note
    save_key(keys, "exa", EXA_KEY)
    search.choose("exa")
    asyncio.run(keys.remove("exa"))

    _hits, note = run(search)

    assert note == "Exa key missing, used DuckDuckGo. Add it in Settings → Tools."
    assert vendors.requests == []
    assert len(duckduckgo.calls) == 1
