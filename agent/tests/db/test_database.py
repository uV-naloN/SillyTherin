"""SQLite database: schema, Alembic migrations, placement and injection."""

import os
import sqlite3

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from sillytherin_agent.db import engine as db
from sillytherin_agent.db.schema import metadata
from sillytherin_agent.features.datasets.models import (
    PoolEntry,
    PoolFile,
    ProjectDataset,
)
from sillytherin_agent.features.datasets.repository import project_datasets as ds
from sillytherin_agent.features.datasets.repository.pool import DatasetPool
from sillytherin_agent.features.notebook.clients import KernelRegistry
from sillytherin_agent.features.notebook.models import ContainerMounts
from sillytherin_agent.features.projects import service as project_service

APP_TABLES = {
    "projects",
    "pool_entries",
    "pool_files",
    "project_datasets",
    "project_dataset_files",
    "chats",
    "chat_messages",
}
UNKNOWN_REVISION = "9999"
LATEST_REVISION = "0008"


def test_kaggle_source_migration_preserves_existing_dataset_links(root) -> None:
    engine = db.database_for(root)
    migrate(engine, command.downgrade, "0004")
    seed_downloaded_dataset(engine)
    migrate(engine, command.upgrade, LATEST_REVISION)
    with engine.begin() as connection:
        insert_kaggle_pool_row(connection)
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
        assert (
            connection.execute(
                text("SELECT pool_entry_pk FROM project_datasets")
            ).scalar_one()
            == 1
        )
    assert file_list_paths(engine) == ["a.csv", "b.csv"]
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM pool_entries WHERE source = 'kaggle'"))
    migrate(engine, command.downgrade, "0004")
    with pytest.raises(IntegrityError), engine.begin() as connection:
        insert_kaggle_pool_row(connection)
    assert file_list_paths(engine) == ["a.csv", "b.csv"]


def test_downgrade_refuses_when_kaggle_entries_exist(root) -> None:
    engine = db.database_for(root)
    with engine.begin() as connection:
        insert_kaggle_pool_row(connection)
    with pytest.raises(RuntimeError, match="Remove Kaggle datasets"):
        migrate(engine, command.downgrade, "0004")
    assert current_revisions(engine) == (LATEST_REVISION,)
    with engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT slug FROM pool_entries WHERE source = 'kaggle'")
            ).scalar_one()
            == "kaggle-sample"
        )


def insert_kaggle_pool_row(connection) -> None:
    connection.execute(
        text(
            "INSERT INTO pool_entries (slug, source, source_id, revision, name) "
            "VALUES ('kaggle-sample', 'kaggle', 'ana/sample', '2', 'Sample')"
        )
    )


@pytest.fixture
def root(tmp_path):
    """An empty workspaces_dir; its cached Engine is dropped afterwards."""
    workspace_root = tmp_path / "workspaces"
    yield workspace_root
    db.close_database(workspace_root)


def current_revisions(engine) -> tuple[str, ...]:
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_heads()


def table_names(engine) -> set[str]:
    return set(inspect(engine).get_table_names())


def stored_revision(database_file) -> str:
    """Read alembic_version with plain sqlite3, outside the app's engine."""
    with sqlite3.connect(database_file) as connection:
        return connection.execute("SELECT version_num FROM alembic_version").fetchone()[
            0
        ]


# ---- Schema and migrations · integration
# Baseline: Given an empty `tmp_path/workspaces` · When `database_for(root)` is called


def test_first_open_creates_database_at_head(root):
    # baseline
    # Changed: —
    # Then: sillytherin.db exists; alembic_version = head; all five tables exist
    # Demonstrates: a fresh workspace gets the full schema with no manual step
    engine = db.database_for(root)

    assert db.database_path(root).is_file()
    assert current_revisions(engine) == (LATEST_REVISION,)
    assert APP_TABLES <= table_names(engine)


def test_second_open_reuses_database_without_migrating(root):
    # edge
    # Changed: called twice (and on a second Engine)
    # Then: same file; no revision applied the second time; rows kept
    # Demonstrates: upgrading at every start is safe
    first = db.database_for(root)
    assert db.database_for(root) is first
    with first.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO projects (slug, name, created_at) VALUES ('p1', 'P1', 't')"
            )
        )

    db.close_database(root)
    second = db.database_for(root)

    assert second is not first
    assert current_revisions(second) == (LATEST_REVISION,)
    with second.connect() as connection:
        assert connection.execute(
            text("SELECT slug FROM projects")
        ).scalars().all() == ["p1"]


def test_migrations_match_table_definitions(root):
    # edge
    # Changed: compare upgrade head with schema.metadata (Alembic compare_metadata)
    # Then: no differences
    # Demonstrates: the migration and the code can't drift
    engine = db.database_for(root)

    with engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), metadata)

    assert differences == []


def test_downgrade_to_base_removes_all_tables(root):
    # edge
    # Changed: downgrade base after upgrade
    # Then: no app tables left
    # Demonstrates: the rollback path works
    engine = db.database_for(root)
    config = db.alembic_config()

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "base")

    assert table_names(engine) & APP_TABLES == set()


def test_foreign_keys_are_enforced_on_every_connection(root):
    # negative
    # Changed: insert a project_datasets row whose pool_entry_pk doesn't exist, on a fresh pooled connection
    # Then: IntegrityError; no row
    # Demonstrates: the FK actually holds (the PRAGMA isn't forgotten)
    db.database_for(root)
    fresh_engine = db.create_workspace_engine(db.database_path(root))
    try:
        with pytest.raises(IntegrityError), fresh_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO projects (slug, name, created_at) VALUES ('p1', 'P1', 't')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO project_datasets (project_pk, slug, pool_entry_pk, position, status) "
                    "VALUES (1, 'd', 999, 0, 'ready')"
                )
            )
        with fresh_engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT count(*) FROM project_datasets")
                ).scalar()
                == 0
            )
    finally:
        fresh_engine.dispose()


def test_database_from_newer_version_stops_startup(root):
    # negative
    # Changed: alembic_version set to "9999"
    # Then: SystemExit with the "newer version" text; file bytes unchanged
    # Demonstrates: the app never writes to a schema it doesn't know
    engine = db.database_for(root)
    with engine.begin() as connection:
        connection.execute(
            text(f"UPDATE alembic_version SET version_num = '{UNKNOWN_REVISION}'")
        )
    db.close_database(root)

    with pytest.raises(SystemExit, match="newer SillyTherin") as stopped:
        db.database_for(root)

    assert isinstance(stopped.value, db.DatabaseUnusable)
    assert stored_revision(db.database_path(root)) == UNKNOWN_REVISION


def test_unreadable_database_file_stops_startup(root):
    # negative
    # Changed: sillytherin.db contains random bytes
    # Then: SystemExit with the "damaged" text; file bytes unchanged
    # Demonstrates: a broken file gives steps, not a stack trace
    root.mkdir(parents=True)
    garbage = os.urandom(4096)
    db.database_path(root).write_bytes(garbage)

    with pytest.raises(SystemExit, match="damaged"):
        db.database_for(root)

    assert db.database_path(root).read_bytes() == garbage


# ---- Database placement and injection · unit / integration
# Baseline: Given a workspace at head


def test_database_file_is_outside_kernel_mounts(root):
    # negative
    # Changed: KernelRegistry.run_arguments(...) for a project
    # Then: no mount source is, or contains, sillytherin.db or the workspaces/ root
    # Demonstrates: kernel code can't edit app data
    mounts = ContainerMounts(
        root / "p1" / "files", root / ".kernels" / "p1", root / ".dataset-pool"
    )
    arguments = KernelRegistry().run_arguments(
        "rc-kernel-x", "p1", mounts, (1, 2, 3, 4, 5)
    )
    sources = [
        arguments[i + 1].split("source=")[1].split(",")[0]
        for i, a in enumerate(arguments)
        if a == "--mount"
    ]
    database_file = db.database_path(root)

    assert sources and str(root) not in sources
    assert not any(database_file.is_relative_to(source) for source in sources)


def test_sql_metacharacters_are_stored_as_plain_text(root):
    # negative
    # Changed: project name `x'); DROP TABLE projects; --`, file path `a'b.csv`, license `"; --`
    # Then: stored and read back verbatim; all tables still exist
    # Demonstrates: values never become SQL
    hostile_name, hostile_path, hostile_license = (
        "x'); DROP TABLE projects; --",
        "a'b.csv",
        '"; --',
    )
    project = project_service.create_project(hostile_name, root)
    pool = DatasetPool(root)
    pool.add_entry(
        PoolEntry(
            "zenodo-1",
            "zenodo",
            "1",
            None,
            hostile_name,
            None,
            hostile_license,
            [PoolFile(hostile_path, 1, None, True)],
        )
    )
    pool.save_index()
    ds.save_project_datasets(
        project.id,
        [
            ProjectDataset(
                "zenodo-1", "zenodo-1", [hostile_path], "ready", [hostile_path]
            )
        ],
        root,
    )

    assert project_service.get_project(project.id, root).name == hostile_name
    entry = DatasetPool(root).get_entry("zenodo-1")
    assert (entry.license, entry.files[0].path) == (hostile_license, hostile_path)
    assert ds.load_project_datasets(project.id, root)[0].files == [hostile_path]
    assert APP_TABLES <= table_names(db.database_for(root))


# ---- Storage: both kinds in one table · integration (real SQLite)
# Baseline: Given a workspace with project `p` and a downloaded dataset `hf-x` (pool entry + 2 file rows) ·
#   When migration 0002 runs up or down


def migrate(engine, step, revision: str) -> None:
    """Run one Alembic step the way the app does: foreign keys off around the transaction."""
    config = db.alembic_config()
    with (
        engine.connect() as connection,
        db.foreign_keys_off(connection),
        connection.begin(),
    ):
        config.attributes["connection"] = connection
        step(config, revision)


def seed_downloaded_dataset(engine) -> None:
    """Project p with dataset hf-x (pool entry hf-x@1) listing a.csv and b.csv."""
    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO projects (slug, name, created_at) VALUES ('p', 'P', 't')")
        )
        connection.execute(
            text(
                "INSERT INTO pool_entries (slug, source, source_id, name, created_at) "
                "VALUES ('hf-x@1', 'huggingface', 'o/x', 'X', 't')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO project_datasets (project_pk, slug, pool_entry_pk, position, status) VALUES (1, 'hf-x', 1, 0, 'ready')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO project_dataset_files (dataset_pk, position, path) VALUES (1, 0, 'a.csv'), (1, 1, 'b.csv')"
            )
        )


def insert_created_row(engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO project_datasets (project_pk, slug, position, status, origin, path, size_bytes, mtime_ns, inode) "
                "VALUES (1, 'file-iris-csv', 1, 'ready', 'created', 'Iris.csv', 4551, 1, 7)"
            )
        )


def insert_link_entry(engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO pool_entries (slug, source, source_id, name, created_at) "
                "VALUES ('link-example-org--iris-csv@abc1234', 'link', 'https://example.org/iris.csv', 'iris.csv', 't')"
            )
        )


def file_list_paths(engine) -> list[str]:
    with engine.connect() as connection:
        return list(
            connection.execute(
                text("SELECT path FROM project_dataset_files ORDER BY position")
            ).scalars()
        )


def test_migration_0002_marks_existing_rows_downloaded(root):
    # edge
    # Changed: upgrade a 0001 database with rows
    # Then: every old row `origin = 'downloaded'`, pool entry kept, `status_known` check still there,
    #   and every `project_dataset_files` row intact (the rebuild must not cascade-delete them)
    # Demonstrates: upgrade loses nothing
    engine = db.database_for(root)
    migrate(engine, command.downgrade, "0001")
    seed_downloaded_dataset(engine)

    migrate(engine, command.upgrade, "head")

    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT origin, pool_entry_pk, path FROM project_datasets")
        ).one()
    assert tuple(row) == ("downloaded", 1, None)
    assert file_list_paths(engine) == ["a.csv", "b.csv"]
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(text("UPDATE project_datasets SET status = 'missing'"))


def test_migration_0002_downgrade_drops_created_rows_only(root):
    # edge
    # Changed: downgrade to 0001
    # Then: created rows gone, downloaded rows and their `project_dataset_files` intact,
    #   `pool_entry_pk` NOT NULL again; files on disk untouched
    # Demonstrates: rollback is safe
    engine = db.database_for(root)
    seed_downloaded_dataset(engine)
    insert_created_row(engine)
    created_file = root / "p" / "files" / "Iris.csv"
    created_file.parent.mkdir(parents=True)
    created_file.write_text("a,b\n")

    migrate(engine, command.downgrade, "0001")

    with engine.connect() as connection:
        assert list(
            connection.execute(text("SELECT slug FROM project_datasets")).scalars()
        ) == ["hf-x"]
    assert file_list_paths(engine) == ["a.csv", "b.csv"]
    columns = {
        column["name"]: column
        for column in inspect(engine).get_columns("project_datasets")
    }
    assert columns["pool_entry_pk"]["nullable"] is False and "origin" not in columns
    assert created_file.read_text() == "a,b\n"


def test_upgrade_with_foreign_keys_on_would_empty_file_lists(root):
    # proves why engine.foreign_keys_off exists
    # Changed: the same upgrade, but run inside one transaction with foreign keys on
    # Then: project_dataset_files is emptied by the table rebuild's DROP
    # Demonstrates: the guard in upgrade_to_latest is load-bearing
    engine = db.database_for(root)
    migrate(engine, command.downgrade, "0001")
    seed_downloaded_dataset(engine)
    config = db.alembic_config()

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0002")

    assert file_list_paths(engine) == []


# ---- The database accepts the link source
# Baseline: Given a workspace database at the previous revision · When it is upgraded


def test_upgrade_allows_link_source(root):
    # Then: a pool entry with source 'link' can be stored and existing rows are unchanged
    # Demonstrates: pasted-link downloads can be saved
    engine = db.database_for(root)
    migrate(engine, command.downgrade, "0002")
    seed_downloaded_dataset(engine)

    migrate(engine, command.upgrade, "head")

    insert_link_entry(engine)
    with engine.connect() as connection:
        sources = list(
            connection.execute(
                text("SELECT source FROM pool_entries ORDER BY pk")
            ).scalars()
        )
        dataset = connection.execute(
            text("SELECT slug, pool_entry_pk FROM project_datasets")
        ).one()
    assert sources == ["huggingface", "link"]
    assert tuple(dataset) == ("hf-x", 1)
    assert file_list_paths(engine) == ["a.csv", "b.csv"]


def test_unknown_source_still_refused(root):
    # Then: source 'ftp' is still refused
    # Demonstrates: the source list stays closed
    engine = db.database_for(root)
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO pool_entries (slug, source, source_id, name, created_at) VALUES ('x', 'ftp', 'x', 'x', 't')"
            )
        )


def test_downgrade_refuses_with_link_rows(root):
    # Then: a downgrade with a link row stops with a clear message and keeps the data
    # Demonstrates: a downgrade never orphans a project's dataset
    engine = db.database_for(root)
    migrate(engine, command.downgrade, "0004")
    insert_link_entry(engine)

    with pytest.raises(RuntimeError, match="pasted links"):
        migrate(engine, command.downgrade, "0002")

    assert current_revisions(engine) == ("0004",)
    with engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM pool_entries WHERE source = 'link'")
            ).scalar()
            == 1
        )


# ---- Migration · integration (real SQLite file)
# Baseline: Given a database at `0003` with one pool entry and one created row · When upgraded to `0004`


NEW_COLUMNS = {
    "pool_entries": {"description"},
    "project_datasets": {"columns", "assistant_description", "created_by"},
}


def column_names(engine, table: str) -> set[str]:
    return {column["name"] for column in inspect(engine).get_columns(table)}


def seed_created_row(engine) -> None:
    """A created file row in project p (seed_downloaded_dataset makes the project)."""
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO project_datasets (project_pk, slug, position, status, origin, path, size_bytes, mtime_ns) "
                "VALUES (1, 'file-iris-csv', 1, 'ready', 'created', 'Iris.csv', 10, 1)"
            )
        )


def at_0003_with_rows(root):
    engine = db.database_for(root)
    migrate(engine, command.downgrade, "0003")
    seed_downloaded_dataset(engine)
    seed_created_row(engine)
    return engine


def test_0004_adds_the_four_columns_as_null(root):
    # Positive · Changed: —
    # Then: four columns exist, rows NULL, other data unchanged; `created_by` check rejects other values
    # Demonstrates: old projects keep working
    engine = at_0003_with_rows(root)
    assert not NEW_COLUMNS["project_datasets"] & column_names(
        engine, "project_datasets"
    )

    migrate(engine, command.upgrade, "head")

    for table, names in NEW_COLUMNS.items():
        assert names <= column_names(engine, table)
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT slug, origin, columns, assistant_description, created_by FROM project_datasets ORDER BY position"
            )
        ).all()
        entry = connection.execute(
            text("SELECT slug, description FROM pool_entries")
        ).one()
    assert [tuple(r) for r in rows] == [
        ("hf-x", "downloaded", None, None, None),
        ("file-iris-csv", "created", None, None, None),
    ]
    assert tuple(entry) == ("hf-x@1", None)
    assert file_list_paths(engine) == ["a.csv", "b.csv"]
    with engine.begin() as connection:
        for value in ("assistant", "user", "upload"):
            connection.execute(
                text(
                    f"UPDATE project_datasets SET created_by = '{value}' WHERE slug = 'file-iris-csv'"
                )
            )
    with (
        pytest.raises(IntegrityError, match="created_by_known"),
        engine.begin() as connection,
    ):
        connection.execute(
            text(
                "UPDATE project_datasets SET created_by = 'model' WHERE slug = 'file-iris-csv'"
            )
        )


def test_0004_downgrade_drops_the_four_columns(root):
    # Positive · Changed: downgrade
    # Then: columns gone; rows intact
    # Demonstrates: rollback
    engine = at_0003_with_rows(root)
    migrate(engine, command.upgrade, "head")
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE project_datasets SET assistant_description = 'note', created_by = 'user'"
            )
        )

    migrate(engine, command.downgrade, "0003")

    for table, names in NEW_COLUMNS.items():
        assert not names & column_names(engine, table)
    with engine.connect() as connection:
        slugs = (
            connection.execute(
                text("SELECT slug FROM project_datasets ORDER BY position")
            )
            .scalars()
            .all()
        )
    assert slugs == ["hf-x", "file-iris-csv"]
    assert file_list_paths(engine) == ["a.csv", "b.csv"]


def seed_saved_chat(
    connection, *, slug: str = "chat-1", title: str = "Compare churn"
) -> None:
    connection.execute(
        text(
            "INSERT INTO chats (slug, project_pk, title, created_at, last_active_at) "
            "VALUES (:slug, 1, :title, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        ),
        {"slug": slug, "title": title},
    )
    chat_pk = connection.execute(
        text("SELECT pk FROM chats WHERE slug = :slug"), {"slug": slug}
    ).scalar_one()
    connection.execute(
        text(
            'INSERT INTO chat_messages (chat_pk, position, entry) VALUES (:chat_pk, 0, \'{"role": "user", "content": "hi"}\')'
        ),
        {"chat_pk": chat_pk},
    )


def test_chat_history_migration_adds_empty_tables(root) -> None:
    # Positive · Changed: upgrade from 0005 with an existing project
    # Then: chats and chat_messages exist, are empty, foreign_key_check is clean, project untouched
    engine = db.database_for(root)
    migrate(engine, command.downgrade, "0005")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO projects (slug, name, created_at) VALUES ('p1', 'Workspace One', 't')"
            )
        )

    migrate(engine, command.upgrade, LATEST_REVISION)

    assert {"chats", "chat_messages"} <= table_names(engine)
    with engine.connect() as connection:
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
        assert connection.execute(text("SELECT count(*) FROM chats")).scalar_one() == 0
        assert (
            connection.execute(text("SELECT count(*) FROM chat_messages")).scalar_one()
            == 0
        )
        assert connection.execute(
            text("SELECT slug FROM projects")
        ).scalars().all() == ["p1"]


def test_deleting_a_workspace_row_removes_its_chats_and_messages(root) -> None:
    # Edge · Changed: delete the owning project row
    # Then: its chats and chat_messages cascade away
    engine = db.database_for(root)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO projects (slug, name, created_at) VALUES ('p1', 'Workspace One', 't')"
            )
        )
        seed_saved_chat(connection)
        connection.execute(text("DELETE FROM projects WHERE slug = 'p1'"))
        assert connection.execute(text("SELECT count(*) FROM chats")).scalar_one() == 0
        assert (
            connection.execute(text("SELECT count(*) FROM chat_messages")).scalar_one()
            == 0
        )


def test_downgrade_refuses_when_saved_chats_exist(root) -> None:
    # Negative · Changed: downgrade to 0005 while a chat is saved
    # Then: RuntimeError; revision stays at 0006; chat remains intact
    engine = db.database_for(root)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO projects (slug, name, created_at) VALUES ('p1', 'Workspace One', 't')"
            )
        )
        seed_saved_chat(connection)

    with pytest.raises(RuntimeError, match="Delete saved chats"):
        migrate(engine, command.downgrade, "0005")

    assert current_revisions(engine) == (LATEST_REVISION,)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT slug FROM chats")).scalars().all() == [
            "chat-1"
        ]


def test_title_longer_than_the_limit_is_refused_by_the_database(root) -> None:
    # Negative · Changed: raw insert with a 61-character title
    # Then: IntegrityError from the table's length check
    engine = db.database_for(root)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO projects (slug, name, created_at) VALUES ('p1', 'Workspace One', 't')"
            )
        )

    with pytest.raises(IntegrityError), engine.begin() as connection:
        seed_saved_chat(connection, title="x" * 61)


# ---- Provider keys migration · integration


def test_migration_0007_reads_nothing_from_env(root, monkeypatch) -> None:
    # Changed: OPENROUTER_API_KEY is set when a fresh database is created
    # Then: no key rows exist
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-env-key-9z8y")
    engine = db.database_for(root)

    with engine.connect() as connection:
        assert (
            connection.execute(text("SELECT count(*) FROM provider_keys")).scalar_one()
            == 0
        )


def test_downgrade_refuses_while_keys_are_saved(root) -> None:
    # Changed: a key is saved, then downgrade to 0006
    # Then: it raises and the key is still there (SEC12)
    engine = db.database_for(root)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO provider_keys (provider, api_key) VALUES ('groq', 'fake-key-a1b2')"
            )
        )

    with pytest.raises(RuntimeError, match="Remove your provider keys"):
        migrate(engine, command.downgrade, "0006")

    assert current_revisions(engine) == (LATEST_REVISION,)
    with engine.connect() as connection:
        assert (
            connection.execute(text("SELECT api_key FROM provider_keys")).scalar_one()
            == "fake-key-a1b2"
        )
