"""Projects and notebook files on disk."""

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from sillytherin_agent.db.engine import database_for
from sillytherin_agent.features.notebook import repository as store
from sillytherin_agent.features.notebook import rules as notebook_rules
from sillytherin_agent.features.projects import constants as project_constants
from sillytherin_agent.features.projects import repository as project_repository
from sillytherin_agent.features.projects import service as project_service
from sillytherin_agent.features.projects.constants import PROJECT_ID_RE
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "workspaces"


def test_project_name_becomes_safe_slug():
    # Demonstrates: any name works, folder names stay safe
    assert project_repository.slugify("Tokyo Housing!!") == "tokyo-housing"
    assert project_repository.slugify("  Nhà ở Tokyo  ") == "nha-o-tokyo"
    assert project_repository.slugify("東京") == "project"  # nothing Latin left
    assert PROJECT_ID_RE.match(project_repository.slugify("x" * 200))


def test_default_project_created_on_first_start(root):
    # Demonstrates: the app is usable right away
    project = project_service.ensure_default_project(root)
    assert project.id == project_constants.DEFAULT_PROJECT_ID
    assert [p.id for p in project_service.list_projects(root)] == ["default"]
    # A second start doesn't create another one
    project_service.ensure_default_project(root)
    assert len(project_service.list_projects(root)) == 1


def test_duplicate_name_gets_unique_id(root):
    # Demonstrates: projects never overwrite each other
    first = project_service.create_project("Tokyo housing", root)
    nb = store.load_notebook(first.id, root)
    notebook_rules.add_cell(nb, "code", None)
    store.save_notebook(first.id, nb, root)

    second = project_service.create_project("Tokyo housing", root)
    assert second.id == "tokyo-housing-2"
    assert len(store.load_notebook(first.id, root).cells) == 1


def project_rows(root) -> list[tuple[str, str]]:
    with database_for(root).connect() as connection:
        return [
            tuple(row)
            for row in connection.execute(
                text("SELECT slug, name FROM projects ORDER BY pk")
            )
        ]


def insert_project_row(root, slug: str) -> None:
    with database_for(root).begin() as connection:
        connection.execute(
            text(
                "INSERT INTO projects (slug, name, created_at) VALUES (:slug, 'Hand made', 't')"
            ),
            {"slug": slug},
        )


def test_new_project_is_a_row_with_notebook_and_files_dir(root):
    # rewrite of test_new_project_has_empty_notebook_and_files_dir
    # Changed: —
    # Then: row (slug tokyo-housing, "Tokyo housing", created_at); folder has notebook.ipynb and files/; **no** project.json
    # Demonstrates: projects live in the DB, notebooks stay files
    project = project_service.create_project("Tokyo housing", root)

    folder = root / project.id
    assert project.id == "tokyo-housing"
    assert project_rows(root) == [("tokyo-housing", "Tokyo housing")]
    assert project_service.get_project("tokyo-housing", root) == project
    assert (folder / "files").is_dir()
    assert not (folder / "project.json").exists()
    notebook = store.load_notebook(project.id, root)
    assert notebook.cells == []
    assert notebook_rules.get_version(notebook) == 0


def test_projects_are_listed_by_name_then_id(root):
    # edge
    # Changed: three projects, names differing only in case
    # Then: same order as today (name.lower(), then id)
    # Demonstrates: sorting didn't change
    project_service.create_project("beta", root, project_id="b2")
    project_service.create_project("Alpha", root, project_id="a1")
    project_service.create_project("Beta", root, project_id="b1")

    assert [p.id for p in project_service.list_projects(root)] == ["a1", "b1", "b2"]


@pytest.mark.parametrize(
    "bad_name", ["", "   ", "x" * (project_constants.PROJECT_NAME_MAX + 1)]
)
def test_bad_project_names_are_rejected_without_a_row(root, bad_name):
    # negative
    # Changed: name "", "   ", 81 chars
    # Then: BAD_NAME; no row; no folder
    # Demonstrates: validation still runs before any write
    project_service.ensure_default_project(root)

    with pytest.raises(WorkspaceError) as rejected:
        project_service.create_project(bad_name, root)

    assert rejected.value.code == ErrorCode.BAD_NAME
    assert project_rows(root) == [("default", "Default")]
    assert sorted(p.name for p in root.iterdir() if p.is_dir()) == ["default"]


def test_failed_folder_create_leaves_no_row(root, monkeypatch):
    # negative
    # Changed: mkdir raises OSError
    # Then: error raised; no row
    # Demonstrates: a project is never half-created
    project_service.ensure_default_project(root)
    real_mkdir = Path.mkdir

    def refuse_project_folder(self, *args, **kwargs):
        if self.name == "tokyo-housing":
            raise OSError("disk full")
        return real_mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", refuse_project_folder)

    with pytest.raises(OSError, match="disk full"):
        project_service.create_project("Tokyo housing", root)

    assert project_rows(root) == [("default", "Default")]


def test_id_taken_by_a_folder_without_a_row_is_not_reused(root):
    # negative
    # Changed: workspaces/tokyo-housing/ exists, no row
    # Then: new project gets tokyo-housing-2; old folder untouched
    # Demonstrates: a stray folder is never overwritten
    stray = root / "tokyo-housing"
    stray.mkdir(parents=True)
    (stray / "keep.txt").write_text("mine")

    project = project_service.create_project("Tokyo housing", root)

    assert project.id == "tokyo-housing-2"
    assert sorted(p.name for p in stray.iterdir()) == ["keep.txt"]


def test_unknown_project_is_not_found(root):
    # negative
    # Changed: get_project("nope")
    # Then: NOT_FOUND
    # Demonstrates: same error as today
    project_service.ensure_default_project(root)

    with pytest.raises(WorkspaceError) as missing:
        project_service.get_project("nope", root)

    assert missing.value.code == ErrorCode.NOT_FOUND


def test_tampered_project_row_is_ignored(root, tmp_path):
    # negative
    # Changed: a row with slug ../x inserted by hand
    # Then: not listed; get_project("../x") → NOT_FOUND; nothing outside root touched
    # Demonstrates: a tampered row can't become a path
    project_service.ensure_default_project(root)
    insert_project_row(root, "../x")
    before_outside = sorted(p.name for p in tmp_path.iterdir())

    assert [p.id for p in project_service.list_projects(root)] == ["default"]
    with pytest.raises(WorkspaceError) as missing:
        project_service.get_project("../x", root)
    assert missing.value.code == ErrorCode.NOT_FOUND
    assert sorted(p.name for p in tmp_path.iterdir()) == before_outside


def test_duplicate_project_slug_is_refused_by_the_database(root):
    # negative
    # Changed: insert a second row with slug default directly
    # Then: IntegrityError (UNIQUE); one row
    # Demonstrates: the unique slug holds even when _unique_id is bypassed
    project_service.ensure_default_project(root)

    with pytest.raises(IntegrityError):
        insert_project_row(root, "default")

    assert project_rows(root) == [("default", "Default")]
