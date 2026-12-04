"""The notebook open in JupyterLab: what the model reads, and how a missing or silent page ends a request."""

import asyncio

import pytest

from sillytherin_agent.api.page_bridge import PageBridge
from sillytherin_agent.features.notebook.service.page_notebook import PageNotebook
from sillytherin_agent.shared.errors import WorkspaceError


class FakeOutbox:
    def __init__(self, attached: bool = True) -> None:
        self.sent, self.attached = [], attached

    async def try_send(self, event) -> bool:
        self.sent.append(event)
        return self.attached


def run(coro):
    return asyncio.run(coro)


def test_read_shows_cells_like_the_built_in_notebook():
    # Changed: the page returns two cells
    # Then: header with the path, note, code with output, ids and version
    async def call(op, args):
        assert op == "read"
        return {
            "path": "a.ipynb",
            "version": 3,
            "kernel": "idle",
            "cells": [
                {"id": "n1", "type": "markdown", "source": "# Title"},
                {
                    "id": "c1",
                    "type": "code",
                    "source": "1+1",
                    "execution_count": 1,
                    "status": "done",
                    "outputs": [{"kind": "result", "text": "2"}],
                },
            ],
        }

    text = run(PageNotebook(call).read_for_model("p"))
    assert "JupyterLab notebook: a.ipynb" in text and "[note]\n# Title" in text
    assert "[cell, run 1]\n1+1\n--- output ---\n2\n[id=c1 version=3 done]" in text


def test_run_and_edit_return_the_cell_and_version():
    calls = []

    async def call(op, args):
        calls.append((op, args))
        return {
            "status": "error",
            "execution_count": 4,
            "cell_id": "c9",
            "version": 7,
            "outputs": [{"kind": "error", "text": "NameError"}],
        }

    notebook = PageNotebook(call)
    assert (
        run(notebook.run_for_model("p", "x"))
        == "[cell 4] error: NameError\nCell id: c9; notebook version: 7"
    )
    run(notebook.edit_failed_cell_for_model("p", "c9", "y", 7))
    assert calls == [
        ("run", {"code": "x"}),
        ("edit", {"cell_id": "c9", "source": "y", "version": 7}),
    ]


def test_bridge_answers_the_waiting_request():
    async def scenario():
        outbox = FakeOutbox()
        bridge = PageBridge(outbox)
        task = asyncio.create_task(bridge.call("read", {}))
        await asyncio.sleep(0)
        assert bridge.answer(outbox.sent[0].request_id, True, {"cells": []}, "")
        assert await task == {"cells": []}
        assert not bridge.answer("nobody", True, {}, "")  # nobody waits for it

    run(scenario())


def test_bridge_ends_requests_when_no_page_or_no_answer_or_disconnect():
    async def scenario():
        with pytest.raises(WorkspaceError):  # no page attached
            await PageBridge(FakeOutbox(attached=False)).call("read", {})
        with pytest.raises(WorkspaceError):  # a page that never answers
            await PageBridge(FakeOutbox(), timeout_seconds=0.01).call("read", {})
        bridge = PageBridge(FakeOutbox())
        task = asyncio.create_task(bridge.call("run", {"code": "1"}))
        await asyncio.sleep(0)
        bridge.fail_all("JupyterLab disconnected from the agent.")  # the tab closed
        with pytest.raises(WorkspaceError, match="disconnected"):
            await task
        bridge = PageBridge(FakeOutbox())
        task = asyncio.create_task(bridge.call("run", {}))
        await asyncio.sleep(0)
        bridge.answer(
            bridge._outbox.sent[0].request_id, False, {}, "Open a notebook first."
        )  # the page refused
        with pytest.raises(WorkspaceError, match="Open a notebook"):
            await task

    run(scenario())


def test_tools_use_the_jupyterlab_notebook_only_in_a_chat_that_asked_for_it():
    # Changed: the same bound notebook, inside a chat with and without a page notebook
    # Then: the page notebook answers only in the chat that has one
    # Demonstrates: the app's own frontend keeps its own notebook
    from sillytherin_agent.agent.context import ChatContext, current_chat
    from sillytherin_agent.bootstrap import ChatNotebook
    from sillytherin_agent.features.chat.service.session_init import PAGE_NOTEBOOK_KEY

    class Own:
        async def read_for_model(self, project_id):
            return "own"

    class Page:
        async def read_for_model(self, project_id):
            return "page"

    class State(dict):
        def get(self, key):
            return super().get(key)

    notebook = ChatNotebook(Own())  # type: ignore[arg-type]
    assert run(notebook.read_for_model("p")) == "own"  # outside a chat
    for value, expected in ((None, "own"), (Page(), "page")):
        state = State({PAGE_NOTEBOOK_KEY: value} if value else {})
        token = current_chat.set(ChatContext(state, None, None))  # type: ignore[arg-type]
        try:
            assert run(notebook.read_for_model("p")) == expected
        finally:
            current_chat.reset(token)
