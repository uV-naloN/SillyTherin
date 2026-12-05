"""Pure workspace rules: text sniff, name filter, inside check."""

from sillytherin_agent.features.workspace.rules import (
    is_inside,
    looks_like_text,
    matches_pattern,
)


def test_empty_file_is_text():
    assert looks_like_text(b"") is True


def test_utf8_with_accents_is_text():
    assert looks_like_text("café ✓".encode()) is True


def test_character_cut_at_the_sniff_limit_is_text():
    assert looks_like_text(b"a" * 4095 + "é".encode()[:1]) is True


def test_nul_byte_is_not_text():
    assert looks_like_text(b"abc\x00def") is False


def test_invalid_utf8_is_not_text():
    assert looks_like_text(b"\xff\xfe\xfa") is False


def test_pattern_ignores_case():
    assert matches_pattern("plot.PNG", "*.png") is True


def test_sibling_with_the_same_prefix_is_outside():
    assert is_inside("/w/lab", "/w/lab-old") is False
