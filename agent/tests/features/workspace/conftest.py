"""A real workspace tree on disk and a snapshot of it, for the workspace tests."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from sillytherin_agent.features.workspace.service import WorkspaceFiles

PNG_HEAD = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + bytes(range(256)) * 80
PDF_HEAD = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n\x00\x01binary"


def workspace_tree(root: Path) -> Path:
    """The open folder with text, image, PDF, hidden and empty items, an outside folder beside it, and shortcuts."""
    (root / "src").mkdir(parents=True)
    (root / "data").mkdir()
    (root / ".config").mkdir()
    (root / "empty").mkdir()
    (root / "locked").mkdir()
    (root / "locked" / "inside.txt").write_text("hidden by mode\n")
    (root / "notes.md").write_text("n" * 299 + "\n")
    (root / "plot.png").write_bytes(PNG_HEAD)
    (root / "report.pdf").write_bytes(PDF_HEAD)
    (root / "src" / "main.py").write_text("print('main')\n")
    (root / "src" / "util.py").write_text("def util(): ...\n")
    (root / "src" / "README.md").write_text("# src\n")
    (root / "data" / "iris.csv").write_text("a,b\n1,2\n")
    (root / ".env").write_text("SECRET=not-shown\n\n")
    (root / ".config" / "app.toml").write_text("x = 1\n")
    outside = root.parent / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret\n")
    (root / "out-link").symlink_to("../outside")
    (root / "linked-src").symlink_to("src")
    return root


def tree_snapshot(path: Path) -> dict[str, tuple[int, int, int]]:
    """{relative path: (mtime_ns, size, mode)} of everything under path, shortcuts not followed."""
    snapshot = {}
    for folder, folders, files in os.walk(path, followlinks=False):
        for name in [".", *folders, *files]:
            full = os.path.normpath(os.path.join(folder, name))
            facts = os.lstat(full)
            snapshot[os.path.relpath(full, path)] = (
                facts.st_mtime_ns,
                facts.st_size,
                facts.st_mode,
            )
    return snapshot


@pytest.fixture
def lab(tmp_path: Path) -> Path:
    return workspace_tree(tmp_path / "lab")


@pytest.fixture
def service(tmp_path: Path, lab: Path) -> WorkspaceFiles:
    return WorkspaceFiles(tmp_path / "workspaces", lab_dir=lab)


@pytest.fixture
def lock() -> Iterator:
    """chmod 000 on a path for one test, restored afterwards so the tree can be removed."""
    locked: list[Path] = []

    def apply(path: Path) -> None:
        os.chmod(path, 0)
        locked.append(path)

    yield apply
    for path in locked:
        os.chmod(path, 0o755)


def paths_of(listing) -> list[str]:
    return [entry.path for entry in listing.entries]


def entry_of(listing, path: str):
    return next(entry for entry in listing.entries if entry.path == path)


ROOT_SKIP = pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file modes")
