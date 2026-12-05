"""Project actions and chat workspace binding."""

from pathlib import Path

import pytest

from sillytherin_agent.features.projects import service as project_service
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError
from tests.fakes.chat import FakeSession


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "workspaces"


def test_switch_project_changes_session_and_panel(root, service_factory):
    # Demonstrates: the bottom bar switches projects
    from sillytherin_agent.api.handlers import projects as actions

    project_service.create_project("P", root)
    project_service.create_project("Q", root)
    service = service_factory(root)
    session = FakeSession(project_id="p")
    props = run(actions.switch_project(service, session, "q"))
    assert session.get("project_id") == "q"
    assert props["project"] == {"id": "q", "name": "Q"}


def test_create_project_from_bar_switches_to_it(root, service_factory):
    from sillytherin_agent.api.handlers import projects as actions

    project_service.create_project("P", root)
    service = service_factory(root)
    session = FakeSession(project_id="p")
    props = run(actions.create_and_switch(service, session, "Climate"))
    assert session.get("project_id") == "climate"
    assert props["project"]["name"] == "Climate"
    assert (root / "climate" / "notebook.ipynb").exists()


def test_switch_to_missing_project_is_rejected(root, service_factory):
    from sillytherin_agent.api.handlers import projects as actions

    project_service.create_project("P", root)
    service = service_factory(root)
    session = FakeSession(project_id="p")
    with pytest.raises(WorkspaceError) as err:
        run(actions.switch_project(service, session, "nope"))
    assert err.value.code == ErrorCode.NOT_FOUND
    assert session.get("project_id") == "p"


def run(coro):
    import asyncio

    return asyncio.run(coro)
