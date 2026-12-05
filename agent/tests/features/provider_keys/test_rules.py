"""Group 2 — what a key must look like (AC2, AC7, SEC7)."""

import pytest

from sillytherin_agent.features.provider_keys.exceptions import KeyProblem
from sillytherin_agent.features.provider_keys.rules import (
    check_provider,
    clean_key,
    mask_key,
)

# Baseline: provider groq, key "fake-key-a1b2"
BAD_KEY_TEXT = "That key isn't valid."


def test_mask_is_four_dots_plus_last_four() -> None:
    # Changed: nothing (✅ baseline)
    # Then: "••••a1b2"
    assert mask_key(clean_key("fake-key-a1b2")) == "••••a1b2"
    assert check_provider("groq") == "groq"


def test_key_is_trimmed_before_saving() -> None:
    # Changed: (edge) "  fake-key-a1b2\n"
    # Then: "fake-key-a1b2"
    assert clean_key("  fake-key-a1b2\n") == "fake-key-a1b2"


@pytest.mark.parametrize("pasted", ["", "   ", "\n\t"])
def test_empty_or_spaces_only_key_is_refused(pasted) -> None:
    # Changed: ❌1–2 "" and "   "
    # Then: EMPTY_KEY "Paste a key first"
    with pytest.raises(KeyProblem) as problem:
        clean_key(pasted)
    assert (problem.value.code, problem.value.message) == (
        "EMPTY_KEY",
        "Paste a key first",
    )


@pytest.mark.parametrize(
    "pasted",
    ["Bearer abc123456", "abc123\ndef456", "abc\x00def456", "a" * 513, "abc1234"],
)
def test_a_key_that_cannot_be_a_key_is_refused(pasted) -> None:
    # Changed: ❌3–5, 7 a space or line break inside, a control character, 513 characters, 7 characters
    # Then: BAD_KEY "That key isn't valid."
    with pytest.raises(KeyProblem) as problem:
        clean_key(pasted)
    assert (problem.value.code, problem.value.message) == ("BAD_KEY", BAD_KEY_TEXT)


def test_unknown_provider_is_refused() -> None:
    # Changed: ❌6 provider "openrouterx"
    # Then: BAD_PAYLOAD; the page cannot invent providers
    with pytest.raises(KeyProblem) as problem:
        check_provider("openrouterx")
    assert problem.value.code == "BAD_PAYLOAD"
