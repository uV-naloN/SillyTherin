"""Start arguments: the folder JupyterLab is opened on reaches the agent."""

from pathlib import Path

import pytest

from sillytherin_agent.__main__ import read_arguments, server_settings

START_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "run-sillytherin.sh"


def test_workspace_dir_is_read_and_resolved(tmp_path):
    lab = tmp_path / "lab"
    lab.mkdir()
    arguments = read_arguments(["--workspace-dir", str(lab)])
    assert arguments.workspace_dir == lab.resolve()
    assert server_settings(arguments, page_dir=tmp_path).workspace_dir == lab.resolve()


def test_without_workspace_dir_there_is_none():
    assert read_arguments([]).workspace_dir is None


def test_symlinked_workspace_dir_is_resolved_once(tmp_path):
    lab = tmp_path / "lab"
    lab.mkdir()
    (tmp_path / "link").symlink_to(lab)
    arguments = read_arguments(["--workspace-dir", str(tmp_path / "link")])
    assert arguments.workspace_dir == lab.resolve()


def test_start_script_passes_the_lab_folder():
    assert '--workspace-dir "${WORK_DIR}"' in START_SCRIPT.read_text()


def test_missing_workspace_dir_stops_start_up(tmp_path, capsys):
    with pytest.raises(SystemExit):
        read_arguments(["--workspace-dir", str(tmp_path / "nope")])
    assert "--workspace-dir" in capsys.readouterr().err


def test_file_as_workspace_dir_stops_start_up(tmp_path):
    (tmp_path / "file").write_text("x")
    with pytest.raises(SystemExit):
        read_arguments(["--workspace-dir", str(tmp_path / "file")])
