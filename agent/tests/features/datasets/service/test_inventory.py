"""Inventory replies follow the active project even when the model skips the tool."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from langchain_core.messages import BaseMessage
from langgraph.graph.state import CompiledStateGraph

from sillytherin_agent.agent.middleware.model_tool_calls import ToolArgumentStream
from sillytherin_agent.agent.progress import Progress
from sillytherin_agent.bootstrap import TurnToolContext
from sillytherin_agent.features.chat.service import turn
from sillytherin_agent.features.datasets.service.created_files import CreatedDatasets
from sillytherin_agent.features.datasets.service.downloads import DatasetService
from sillytherin_agent.features.datasets.tools import list as dataset_list
from sillytherin_agent.features.projects import constants as project_constants
from sillytherin_agent.features.projects import service as project_service
from sillytherin_agent.features.projects.service import set_active_project
from tests.fakes.agent import ready_chat
from tests.fakes.scripted_chat_model import ScriptedChatModel
from tests.fakes.tool_calls import call_tool


@pytest.mark.usefixtures("catalog")
@pytest.mark.xfail(
    reason="Chat can publish a dataset reply without reading the active project inventory",
    raises=AssertionError,
    strict=True,
)
def test_inventory_reply_checks_empty_project_after_switch(
    run_one_turn,
    turn_services,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    populated_project = "project-a"
    empty_project = "project-b"
    dataset_name = "project-a-only.csv"
    project_service.create_project("Project A", tmp_path, project_id=populated_project)
    project_service.create_project("Project B", tmp_path, project_id=empty_project)
    project_files = (
        project_service.project_dir(populated_project, tmp_path)
        / project_constants.FILES_DIR
    )
    (project_files / dataset_name).write_text("value\n42\n", encoding="utf-8")
    datasets = DatasetService(root=tmp_path, created=CreatedDatasets(tmp_path))
    datasets.sync_created(populated_project, "user")
    inventory_reads = Mock(wraps=datasets.list_for_model)
    monkeypatch.setattr(datasets, "list_for_model", inventory_reads)
    monkeypatch.setattr(turn_services, "datasets", datasets)
    monkeypatch.setattr(
        turn, "build_chat_model", lambda _request, _api_key=None: ScriptedChatModel()
    )

    async def stream_inventory_reply(
        _agent: CompiledStateGraph,
        _messages: list[BaseMessage],
        answer: turn.CollectedAnswer,
        _progress: Progress,
        _tool_arguments: ToolArgumentStream,
        services: TurnToolContext,
        **_kwargs: object,
    ) -> list[BaseMessage]:
        if services.project_id == populated_project:
            result = await call_tool(dataset_list.dataset_list, {}, services)
            await answer.stream(result.artifact)
            return [result]
        await answer.stream(f"This project contains {dataset_name}.")
        return []

    monkeypatch.setattr(turn, "stream_agent", stream_inventory_reply)
    chat = ready_chat()
    question = "What datasets are here?"
    set_active_project(chat, populated_project)
    first_reply = run_one_turn(chat, text=question).answer
    assert dataset_name in (first_reply.final or "")

    inventory_reads.reset_mock()
    set_active_project(chat, empty_project)
    second_reply = run_one_turn(chat, text=question).answer

    assert second_reply.final == "No datasets in this project yet."
    assert dataset_name not in "".join(second_reply.streamed)
    inventory_reads.assert_any_call(empty_project)
