"""Check when the application creates services and how they share project locks."""

import subprocess
import sys
from pathlib import Path

import pytest

from sillytherin_agent.bootstrap import build_app_container
from tests.conftest import override_config


def test_importing_core_does_not_load_application_settings() -> None:
    script = """
from importlib import import_module
from pathlib import Path
from unittest.mock import patch

with patch("dotenv.load_dotenv", side_effect=AssertionError("loaded .env during import")):
    for source in sorted(Path("sillytherin_agent").rglob("*.py")):
        if "migrations" not in source.parts:
            import_module(".".join(source.with_suffix("").parts))
    from sillytherin_agent.config import settings
    assert settings.cache_info().currsize == 0
"""
    subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=20,
    )


def test_each_app_has_its_own_runtime_and_shared_project_locks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    override_config(
        monkeypatch,
        workspaces_dir=tmp_path,
        kaggle_token_file=tmp_path / "account.json",
    )
    first = build_app_container({})
    second = build_app_container({})

    chat = first.sessions.open_new()
    assert second.sessions.resume(chat.session_id) is None
    assert first.workspace.datasets is not second.workspace.datasets
    assert first.workspace.kernels is not second.workspace.kernels

    created_file_lock = first.workspace.datasets.created.run_lock
    assert created_file_lock is not None
    assert created_file_lock("project") is first.workspace.notebook.run_lock("project")
    assert created_file_lock("project") is not second.workspace.notebook.run_lock(
        "project"
    )
