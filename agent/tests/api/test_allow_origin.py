"""--allow-origin: one more page on this PC (JupyterLab) may open the chat socket; nothing else changes."""

import argparse

import pytest

from sillytherin_agent import __main__ as command
from sillytherin_agent.__main__ import read_arguments, server_settings
from sillytherin_agent.api.guard import is_loopback_origin


def test_allow_origin_adds_exactly_the_named_pages(tmp_path):
    # Changed: python -m sillytherin_agent --allow-origin twice
    # Then: both are extra origins; without the flag there are none
    # Demonstrates: the door is opt-in and named
    assert command.main.__module__ == "sillytherin_agent.__main__"
    assert (
        server_settings(read_arguments([]), page_dir=tmp_path).extra_origins
        == frozenset()
    )
    arguments = read_arguments(
        [
            "--allow-origin",
            "http://127.0.0.1:8888",
            "--allow-origin",
            "http://localhost:8899",
        ]
    )
    assert server_settings(arguments, page_dir=tmp_path).extra_origins == {
        "http://127.0.0.1:8888",
        "http://localhost:8899",
    }


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example",
        "http://evil.example:8888",
        "http://127.0.0.1",
        "http://127.0.0.1:8888/lab",
        "*",
        "http://127.0.0.1.evil.example:8888",
        "null",
    ],
)
def test_allow_origin_refuses_anything_but_this_pc(origin):
    # Changed: a start argument that names another site, a path, no port, or a wildcard
    # Then: argparse exits with an error
    # Demonstrates: the app, which runs code and has no login, is never opened to other sites
    assert not is_loopback_origin(origin)
    with pytest.raises(SystemExit):
        read_arguments(["--allow-origin", origin])


@pytest.mark.parametrize(
    "origin", ["http://127.0.0.1:8888", "http://localhost:1", "http://[::1]:65535"]
)
def test_allow_origin_accepts_this_pc(origin):
    assert is_loopback_origin(origin)
    assert argparse  # the flag parses
    assert read_arguments(["--allow-origin", origin]).allow_origin == [origin]
