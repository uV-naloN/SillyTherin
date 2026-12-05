"""Notebook files on disk."""

from pathlib import Path

import nbformat
import pytest

from sillytherin_agent.features.notebook import repository as store
from sillytherin_agent.features.notebook import rules as notebook_rules
from sillytherin_agent.features.projects import service as project_service


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "workspaces"


def test_notebook_round_trips_cells_and_outputs(root):
    # Demonstrates: work survives restarts
    pid = project_service.create_project("Tokyo housing", root).id
    nb = store.load_notebook(pid, root)
    cell = notebook_rules.add_cell(nb, "code", None)
    notebook_rules.update_cell(nb, cell.id, "x = 5\nx * 2")
    cell.execution_count = 1
    cell.outputs = [
        nbformat.v4.new_output(
            "execute_result", {"text/plain": "10"}, execution_count=1
        )
    ]
    notebook_rules.add_cell(nb, "markdown", cell.id)
    store.save_notebook(pid, nb, root)

    again = store.load_notebook(pid, root)
    assert again == nb


def test_saved_notebook_is_valid_nbformat(root):
    # Demonstrates: file opens in Jupyter/VS Code
    pid = project_service.create_project("Tokyo housing", root).id
    nb = store.load_notebook(pid, root)
    notebook_rules.add_cell(nb, "code", None)
    store.save_notebook(pid, nb, root)
    on_disk = nbformat.read(root / pid / "notebook.ipynb", as_version=4)
    nbformat.validate(on_disk)
    assert (on_disk.nbformat, on_disk.nbformat_minor) >= (4, 5)


def test_save_is_atomic_when_write_fails(root, monkeypatch):
    # Demonstrates: a crash never corrupts a notebook
    pid = project_service.create_project("Tokyo housing", root).id
    path = root / pid / "notebook.ipynb"
    before = path.read_text("utf-8")

    def broken_write(nb, f):
        f.write('{"half": ')
        raise OSError("disk full")

    monkeypatch.setattr(store.nbformat, "write", broken_write)
    nb = store.load_notebook(pid, root)
    notebook_rules.add_cell(nb, "code", None)
    with pytest.raises(OSError):
        store.save_notebook(pid, nb, root)
    assert path.read_text("utf-8") == before
    assert list((root / pid).glob("*.tmp")) == []
