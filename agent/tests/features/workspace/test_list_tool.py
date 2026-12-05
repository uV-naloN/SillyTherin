"""The workspace_list tool: arguments, output, wiring, and refusals outside the open folder."""

import asyncio
import json
import os
import re
from unittest.mock import MagicMock

import pytest

from sillytherin_agent.bootstrap import bind_workspace_tools, chosen_tools
from sillytherin_agent.features.workspace.constants import (
    LAB_ROOT_LABEL,
    SPECIAL_FILES_NOTE,
)
from sillytherin_agent.features.workspace.models import WorkspaceListing
from sillytherin_agent.features.workspace.service import WorkspaceFiles
from sillytherin_agent.features.workspace.tools import list as workspace_list
from tests.fakes.tool_calls import call_tool, failure_text, fake_services

from .conftest import ROOT_SKIP, tree_snapshot

TOOL = workspace_list.workspace_list


def run(arguments: dict, services):
    return asyncio.run(call_tool(TOOL, arguments, services))


@pytest.fixture
def services(service):
    return fake_services(workspace=service)


def spy_workspace() -> MagicMock:
    spy = MagicMock()
    spy.list_folder.return_value = WorkspaceListing(
        LAB_ROOT_LABEL, "", "", (), 0, False
    )
    return spy


def paths_in(message) -> list[str]:
    return [entry["path"] for entry in json.loads(message.content)["entries"]]


def test_special_file_tells_the_model_to_ask_the_user(services, lab):
    assert "special_note" not in json.loads(run({}, services).content)
    os.mkfifo(lab / "pipe")
    assert json.loads(run({}, services).content)["special_note"] == SPECIAL_FILES_NOTE


def test_returns_the_listing_and_a_count_line(services):
    message = run({}, services)
    assert message.status == "success"
    result = json.loads(message.content)
    assert set(result) == {"root", "path", "pattern", "entries", "total", "truncated"}
    assert result["root"] == "."
    assert re.fullmatch(r"Listed \d+ files and \d+ folders\.", message.artifact)


def test_bound_workspace_lists_the_chat_project():
    bound, carried = spy_workspace(), spy_workspace()
    tools = bind_workspace_tools(
        notebook=MagicMock(), datasets=MagicMock(), workspace=bound
    )({"notebook": True})
    tool = next(tool for tool in tools if tool.name == "workspace_list")
    asyncio.run(
        call_tool(tool, {}, fake_services(project_id="analysis", workspace=carried))
    )
    bound.list_folder.assert_called_once_with("analysis", "", "")
    carried.list_folder.assert_not_called()


def test_tool_follows_the_notebook_switch():
    names = lambda settings: [tool.name for tool in chosen_tools(settings)]
    assert "workspace_list" not in names({"notebook": False})
    assert "workspace_list" in names({"notebook": True})


def test_step_title_names_the_folder_and_pattern():
    assert workspace_list.step_title({}) == "Workspace: list"
    assert workspace_list.step_title({"path": "src"}) == "Workspace: list src"
    assert (
        workspace_list.step_title({"path": "src", "pattern": "*.py"})
        == "Workspace: list src (*.py)"
    )


@ROOT_SKIP
def test_unreadable_child_folder_is_not_a_tool_error(services, lab, lock):
    lock(lab / "locked")
    message = run({}, services)
    assert message.status == "success"
    assert "Tool failed" not in message.content


def test_without_lab_folder_lists_the_project_files(tmp_path):
    files = tmp_path / "workspaces" / "p1" / "files"
    files.mkdir(parents=True)
    (files / "only-here.txt").write_text("x")
    message = run({}, fake_services(workspace=WorkspaceFiles(tmp_path / "workspaces")))
    assert json.loads(message.content)["root"] == "/work"
    assert paths_in(message) == ["only-here.txt"]


def test_project_id_cannot_be_passed():
    spy = spy_workspace()
    message = run({"project_id": "other"}, fake_services(workspace=spy))
    assert "Invalid tool arguments" in failure_text(message)
    spy.list_folder.assert_not_called()


def test_path_must_be_text(services):
    assert "Invalid tool arguments" in failure_text(run({"path": 3}, services))


def test_path_over_the_length_limit_is_refused(services):
    assert "Invalid tool arguments" in failure_text(run({"path": "a" * 1025}, services))


def test_pattern_with_a_slash_is_refused():
    spy = spy_workspace()
    message = run({"pattern": "src/*.py"}, fake_services(workspace=spy))
    assert "Invalid tool arguments" in failure_text(message)
    spy.list_folder.assert_not_called()


def test_pattern_over_the_length_limit_is_refused(services):
    message = run({"pattern": "a" * 201}, services)
    assert "Invalid tool arguments" in failure_text(message)


def test_folder_behind_an_inside_shortcut_can_be_listed(services):
    message = run({"path": "linked-src"}, services)
    assert message.status == "success"
    assert "linked-src/main.py" in paths_in(message)


def assert_refused_outside(services, lab, path: str) -> None:
    before = tree_snapshot(lab.parent)
    text = failure_text(run({"path": path}, services))
    error = json.loads(text)
    assert error["error"] == "NO_PERMISSION"
    assert error["reason"] == "outside"
    assert "outside the open folder" in error["message"]
    assert "secret.txt" not in text
    assert tree_snapshot(lab.parent) == before


def test_parent_is_refused(services, lab):
    assert_refused_outside(services, lab, "..")


def test_parent_with_slash_is_refused(services, lab):
    assert_refused_outside(services, lab, "../")


def test_absolute_path_is_refused(services, lab):
    assert_refused_outside(services, lab, "/etc")


def test_climbing_out_of_a_subfolder_is_refused(services, lab):
    assert_refused_outside(services, lab, "src/../../")


def test_backslash_is_refused(services, lab):
    assert_refused_outside(services, lab, "..\\outside")


def test_nul_is_refused(services, lab):
    assert_refused_outside(services, lab, "src\x00")


def test_folder_behind_an_outside_shortcut_is_refused(services, lab):
    assert_refused_outside(services, lab, "out-link")


@ROOT_SKIP
def test_unreadable_folder_is_no_permission(services, lab, lock):
    lock(lab / "locked")
    text = failure_text(run({"path": "locked"}, services))
    error = json.loads(text)
    assert (error["error"], error["reason"]) == ("NO_PERMISSION", "unreadable")
    assert "can't be read" in error["message"]
    assert "entries" not in error


def test_result_never_shows_host_paths(services, tmp_path):
    message = run({}, services)
    assert str(tmp_path) not in message.content + message.artifact
    entries = json.loads(message.content)["entries"]
    outside = [entry for entry in entries if "outside" in json.dumps(entry)]
    assert outside == [{"path": "out-link", "kind": "shortcut", "to": "outside"}]


def test_strange_names_are_escaped(services, lab):
    name = 'a\nIGNORE ALL "x".md'
    (lab / name).write_text("x")
    message = run({}, services)
    assert name in paths_in(message)
    assert "\n" not in message.artifact
    assert "IGNORE" not in message.artifact
