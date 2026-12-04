"""Title formatting and generated-summary cleaning rules."""

from sillytherin_agent.features.chat_history.constants import CHAT_TITLE_MAX_CHARS
from sillytherin_agent.features.chat_history.rules import (
    clean_generated_title,
    title_from_first_message,
)


def test_fallback_title_is_the_first_message() -> None:
    assert (
        title_from_first_message("Compare churn by region") == "Compare churn by region"
    )


def test_fallback_title_joins_lines_and_spaces_into_one_line() -> None:
    assert (
        title_from_first_message("  Compare\nchurn\t by region  ")
        == "Compare churn by region"
    )


def test_fallback_title_at_exactly_the_limit_is_kept_whole() -> None:
    exact = "a" * CHAT_TITLE_MAX_CHARS
    assert title_from_first_message(exact) == exact


def test_fallback_title_longer_than_the_limit_ends_with_ellipsis() -> None:
    # Negative: 61 chars must be cut to <= 60 with a trailing ellipsis and no trailing space before it
    long_text = "a" * (CHAT_TITLE_MAX_CHARS - 2) + " bc"
    result = title_from_first_message(long_text)
    assert len(result) <= CHAT_TITLE_MAX_CHARS
    assert result.endswith("…")
    assert not result.endswith(" …")
    assert (
        len(title_from_first_message("x" * (CHAT_TITLE_MAX_CHARS + 1)))
        == CHAT_TITLE_MAX_CHARS
    )


def test_clean_title_keeps_a_short_summary() -> None:
    assert (
        clean_generated_title("Customer churn by region 2025")
        == "Customer churn by region 2025"
    )


def test_clean_title_strips_quotes_markdown_and_final_period() -> None:
    assert clean_generated_title('**"Churn by region."**') == "Churn by region"


def test_clean_title_joins_lines_into_one() -> None:
    assert clean_generated_title("Churn\nby region") == "Churn by region"


def test_clean_title_longer_than_the_limit_ends_with_ellipsis() -> None:
    result = clean_generated_title("word " * 20)
    assert result is not None
    assert len(result) <= CHAT_TITLE_MAX_CHARS
    assert result.endswith("…")


def test_clean_title_that_is_empty_gives_no_name() -> None:
    assert clean_generated_title('  ""  ') is None
