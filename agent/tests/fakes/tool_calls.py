from types import ModuleType

"""Call a tool the way the agent does, with fake services in its runtime context."""

import dataclasses

from langchain.tools import ToolRuntime
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool

from sillytherin_agent.bootstrap import TurnToolContext
from sillytherin_agent.features.datasets.tools import (
    delete as dataset_delete,
)
from sillytherin_agent.features.datasets.tools import (
    describe as dataset_describe,
)
from sillytherin_agent.features.datasets.tools import (
    download as dataset_download,
)
from sillytherin_agent.features.notebook.tools import run as notebook_run

TEST_CALL_ID = "call-1"
NOTEBOOK_TOOLS_PACKAGE = "sillytherin_agent.features.notebook.tools"
DATASET_TOOLS_PACKAGE = "sillytherin_agent.features.datasets.tools"


def tool_defined_in(module: ModuleType) -> BaseTool:
    """Find a registered tool by the name of its source module."""
    package_name, module_name = module.__name__.rsplit(".", 1)
    prefixes = {DATASET_TOOLS_PACKAGE: "dataset_", NOTEBOOK_TOOLS_PACKAGE: "notebook_"}
    return getattr(module, prefixes.get(package_name, "") + module_name)


async def call_tool(
    tool: BaseTool, arguments: dict, services: TurnToolContext | None
) -> ToolMessage:
    """The tool's message for one call, after the same validation and error handling the agent applies."""
    runtime = ToolRuntime(
        state={},
        context=services,
        config={},
        stream_writer=ignore_stream,
        tool_call_id=TEST_CALL_ID,
        store=None,
    )
    tool_call = {
        "type": "tool_call",
        "id": TEST_CALL_ID,
        "name": tool.name,
        "args": {**arguments, "runtime": runtime},
    }
    return await tool.ainvoke(tool_call)


def ignore_stream(*_chunks: object) -> None:
    return None


async def call_tool_output(
    tool: BaseTool, arguments: dict, services: TurnToolContext | None
) -> tuple[str, str]:
    """(model text, step text) of a call that is expected to succeed."""
    message = await call_tool(tool, arguments, services)
    assert message.status == "success", message.content
    return message.content, message.artifact


def failure_text(message: ToolMessage) -> str:
    """What a failed call told the model, without the shared failure prefix."""
    from sillytherin_agent.agent.tool_kit import TOOL_FAILURE_PREFIX

    assert message.status == "error", message.content
    return message.content.removeprefix(TOOL_FAILURE_PREFIX)


class FakeNotebook:
    async def read_for_model(self, project_id: str) -> str:
        return "cells"

    async def run_for_model(self, project_id: str, code: str) -> str:
        return "4"


class FakeDatasets:
    """Every dataset operation the tools need, returning controlled values."""

    def __init__(self) -> None:
        self.records: list[dict] = []

    async def request(
        self,
        project_id,
        session_id,
        ref,
        files=None,
        update=False,
        *,
        approve,
        pasted_links=frozenset(),
    ):
        raise AssertionError("no download expected")

    def list_for_model(self, project_id):
        return self.records

    def needs_description(self, project_id):
        return [record for record in self.records if record.get("describe") == "write"]

    def project_refs(self, project_id):
        return {record["ref"]: record for record in self.records if record.get("ref")}

    def describe(self, project_id, dataset_id):
        return {
            "dataset_id": dataset_id,
            "name": "Iris",
            "shared_with": 0,
            "size_bytes": 1000,
        }

    async def delete(self, project_id, dataset_id):
        return {"deleted": dataset_id, "freed_bytes": 0, "still_used_by": 0}

    def view_for_model(self, project_id, dataset_id):
        return {"dataset_id": dataset_id, "name": "Iris", "describe": "write"}

    async def save_description(self, project_id, dataset_id, description):
        return {"assistant_description": description}


class FakeWorkspace:
    """workspace_list answers from here: an empty top folder."""

    def list_folder(self, project_id, path="", pattern=""):
        from sillytherin_agent.features.workspace.constants import LAB_ROOT_LABEL
        from sillytherin_agent.features.workspace.models import WorkspaceListing

        return WorkspaceListing(LAB_ROOT_LABEL, path, pattern, (), 0, False)


class FakeSearch:
    """web_search answers from here: fixed hits and no note, unless a test hands in a failure."""

    def __init__(
        self,
        hits: list | None = None,
        *,
        note: str | None = None,
        error: BaseException | None = None,
    ) -> None:
        self.hits = (
            hits
            if hits is not None
            else [{"title": "Iris", "url": "https://example.org", "snippet": "x"}]
        )
        self.note = note
        self.error = error
        self.queries: list[str] = []

    async def search(self, query: str):
        self.queries.append(query)
        if self.error is not None:
            raise self.error
        return self.hits, self.note


def fake_services(**overrides: object) -> TurnToolContext:
    """Fixed fake services for project "p1"; prompts and looks are the app's own unless a test overrides them."""
    services = TurnToolContext(
        notebook=FakeNotebook(),
        datasets=FakeDatasets(),
        project_id="p1",
        session_id="chat-1",
        pasted_links=frozenset(),
        approve_run=notebook_run.ask_approval,
        approve_download=dataset_download.ask_approval,
        confirm_retry=dataset_download.ask_retry,
        approve_delete=dataset_delete.ask_approval,
        looked=dataset_describe.ChatLooks(),
        search=FakeSearch(),
        workspace=FakeWorkspace(),
    )
    return dataclasses.replace(services, **overrides)


async def always_yes(*_details: object) -> bool:
    return True


async def always_no(*_details: object) -> bool:
    return False
