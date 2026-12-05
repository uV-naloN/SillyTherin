"""WorkspaceFiles on a real tree: what one folder listing holds."""

import asyncio
import json
import os
import threading
from pathlib import Path

import pytest

from sillytherin_agent.features.datasets.service.created_scan import scan_data_files
from sillytherin_agent.features.datasets.tools import list as dataset_list
from sillytherin_agent.features.workspace.rules import listing_to_json
from sillytherin_agent.features.workspace.service import WorkspaceFiles
from sillytherin_agent.features.workspace.tools import list as workspace_list
from sillytherin_agent.shared.errors import WorkspaceError
from tests.fakes.tool_calls import call_tool_output, fake_services

from .conftest import ROOT_SKIP, entry_of, paths_of, tree_snapshot

TOP_LEVEL = {"notes.md", "plot.png", "src/", "data/"}


def fill(folder: Path, count: int) -> None:
    folder.mkdir()
    for index in range(count):
        (folder / f"f_{index:04d}.txt").write_text("x")


def project_files(tmp_path: Path) -> Path:
    files = tmp_path / "workspaces" / "p1" / "files"
    files.mkdir(parents=True)
    return files


def pool_link(tmp_path: Path, files: Path) -> None:
    pool = tmp_path / "pool"
    pool.mkdir()
    (pool / "train.csv").write_text("a,b\n1,2\n")
    (files / "datasets" / "titanic").mkdir(parents=True)
    (files / "datasets" / "titanic" / "train.csv").symlink_to(pool / "train.csv")


def test_lists_the_top_level_only(service):
    paths = paths_of(service.list_folder("p1"))
    assert TOP_LEVEL <= set(paths)
    assert "src/main.py" not in paths


def test_lists_a_subfolder_by_path(service):
    paths = paths_of(service.list_folder("p1", "src"))
    assert "src/main.py" in paths
    assert all(path.startswith("src/") for path in paths)


def test_every_file_is_reachable_by_listing_its_folder(service):
    seen = {
        path
        for folder in ("", "src", "data")
        for path in paths_of(service.list_folder("p1", folder))
    }
    assert seen >= {"notes.md", "plot.png", "src/main.py", "data/iris.csv"} | {
        "src/",
        "data/",
    }


@pytest.mark.parametrize(
    ("path", "expected"), [(".", ""), ("./src", "src"), ("src/", "src")]
)
def test_normalises_the_folder_path(service, path, expected):
    assert service.list_folder("p1", path).path == expected


def test_missing_folder_is_not_found(service):
    with pytest.raises(WorkspaceError) as raised:
        service.list_folder("p1", "nope")
    assert (raised.value.code, raised.value.message) == (
        "NOT_FOUND",
        "No folder at that path.",
    )


def test_file_path_is_not_a_folder(service):
    with pytest.raises(WorkspaceError) as raised:
        service.list_folder("p1", "notes.md")
    assert (raised.value.code, raised.value.message) == (
        "NOT_FOUND",
        "That path is a file, not a folder.",
    )


def test_lists_hidden_files_and_folders(service):
    assert {".env", ".config/"} <= set(paths_of(service.list_folder("p1")))


def test_lists_inside_a_hidden_folder(service):
    assert ".config/app.toml" in paths_of(service.list_folder("p1", ".config"))


def test_marks_images_and_pdfs_as_not_text(service):
    listing = service.list_folder("p1")
    assert entry_of(listing, "plot.png").text is False
    assert entry_of(listing, "report.pdf").text is False
    assert entry_of(listing, "notes.md").text is True


def test_not_text_file_carries_its_type(service, lab):
    (lab / "blob").write_bytes(b"\x00\x01\x02")
    listing = service.list_folder("p1")
    assert entry_of(listing, "plot.png").type == "png"
    assert entry_of(listing, "report.pdf").type == "pdf"
    assert entry_of(listing, "blob").type == "unknown"
    assert entry_of(listing, "notes.md").type is None


@ROOT_SKIP
def test_unreadable_file_has_no_text_flag(service, lab, lock):
    lock(lab / "notes.md")
    listing = service.list_folder("p1")
    notes = entry_of(listing, "notes.md")
    assert (notes.state, notes.text) == ("unreadable", None)
    assert "plot.png" in paths_of(listing)


def test_fifo_is_other_and_never_opened(service, lab):
    os.mkfifo(lab / "pipe")
    result = []
    worker = threading.Thread(
        target=lambda: result.append(service.list_folder("p1")), daemon=True
    )
    worker.start()
    worker.join(5)
    assert result, "the listing hung on the pipe"
    pipe = entry_of(result[0], "pipe")
    assert (pipe.kind, pipe.text) == ("other", None)


def test_inside_folder_shortcut_is_marked_and_counted(service):
    link = entry_of(service.list_folder("p1"), "linked-src/")
    assert (link.kind, link.to, link.items) == ("shortcut", "folder", 3)


def test_inside_folder_shortcut_can_be_listed(service):
    assert "linked-src/main.py" in paths_of(service.list_folder("p1", "linked-src"))


def test_inside_file_shortcut_is_marked_and_sized(service, lab):
    (lab / "notes-link").symlink_to("notes.md")
    link = entry_of(service.list_folder("p1"), "notes-link")
    assert (link.to, link.size_bytes, link.text) == ("file", 300, True)


def test_outside_folder_shortcut_shows_nothing_behind_it(service):
    listing = service.list_folder("p1")
    link = entry_of(listing, "out-link")
    assert (link.to, link.items) == ("outside", None)
    assert "secret.txt" not in listing_to_json(listing)


def test_outside_file_shortcut_has_no_size(service, lab):
    (lab / "out-file").symlink_to("../outside/secret.txt")
    link = entry_of(service.list_folder("p1"), "out-file")
    assert (link.to, link.size_bytes, link.text) == ("outside", None, None)


def test_broken_shortcut_is_marked_broken(service, lab):
    (lab / "gone").symlink_to("missing")
    assert entry_of(service.list_folder("p1"), "gone").to == "broken"


def test_relative_shortcut_leaving_the_folder_is_outside(service, lab):
    (lab.parent / "lab-x").mkdir()
    (lab / "src" / "esc").symlink_to("../../lab-x")
    assert entry_of(service.list_folder("p1", "src"), "src/esc").to == "outside"


def test_dataset_pool_links_are_outside(tmp_path):
    files = project_files(tmp_path)
    pool_link(tmp_path, files)
    listing = WorkspaceFiles(tmp_path / "workspaces").list_folder(
        "p1", "datasets/titanic"
    )
    assert entry_of(listing, "datasets/titanic/train.csv").to == "outside"


def test_empty_folder_is_marked_empty(service):
    empty = entry_of(service.list_folder("p1"), "empty/")
    assert (empty.state, empty.items) == ("empty", 0)


@ROOT_SKIP
def test_unreadable_folder_is_marked_and_the_rest_is_complete(service, lab, lock):
    lock(lab / "locked")
    listing = service.list_folder("p1")
    locked = entry_of(listing, "locked/")
    assert (locked.state, locked.items) == ("unreadable", None)
    assert TOP_LEVEL <= set(paths_of(listing))


def test_folder_shows_its_item_count(service):
    src = entry_of(service.list_folder("p1"), "src/")
    assert (src.items, src.state) == (3, None)


def test_folder_removed_while_counting_is_unreadable(service, lab, monkeypatch):
    real_scandir = os.scandir

    def vanishing(path):
        if os.path.basename(path) == "src":
            raise FileNotFoundError(path)
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", vanishing)
    assert entry_of(service.list_folder("p1"), "src/").state == "unreadable"


def test_folder_at_the_cap_is_listed_whole(service, lab):
    fill(lab / "big", 500)
    listing = service.list_folder("p1", "big")
    assert (len(listing.entries), listing.total, listing.truncated) == (500, 500, False)


def test_folder_over_the_cap_is_cut_and_says_so(service, lab):
    fill(lab / "big", 5000)
    listing = service.list_folder("p1", "big")
    assert (len(listing.entries), listing.total, listing.truncated) == (
        500,
        5000,
        True,
    )
    assert "pattern" in json.loads(listing_to_json(listing))["note"]


def test_item_count_stops_at_its_cap(service, lab):
    fill(lab / "big", 1001)
    big = entry_of(service.list_folder("p1"), "big/")
    assert (big.items, big.items_capped) == (1000, True)


def test_pattern_keeps_matching_names(service):
    listing = service.list_folder("p1", "src", "*.py")
    assert paths_of(listing) == ["src/main.py", "src/util.py"]
    assert (listing.total, listing.pattern) == (2, "*.py")


def test_pattern_matches_hidden_names(service):
    assert ".env" in paths_of(service.list_folder("p1", "", ".env*"))


def test_pattern_narrows_a_cut_folder(service, lab):
    fill(lab / "big", 5000)
    listing = service.list_folder("p1", "big", "f_000*")
    assert (listing.total, listing.truncated) == (10, False)


def test_no_match_is_an_empty_list(service):
    listing = service.list_folder("p1", "src", "*.rs")
    assert (listing.entries, listing.total) == ((), 0)


def test_dataset_scan_still_skips_hidden_links_and_non_data(tmp_path):
    files = project_files(tmp_path)
    (files / "data").mkdir()
    (files / "data" / "iris.csv").write_text("a,b\n1,2\n")
    pool_link(tmp_path, files)
    WorkspaceFiles(tmp_path / "workspaces").list_folder("p1")
    assert [snapshot.path for snapshot in scan_data_files(files)] == ["data/iris.csv"]


def test_dataset_list_output_is_unchanged_by_listing(tmp_path):
    project_files(tmp_path)
    services = fake_services(workspace=WorkspaceFiles(tmp_path / "workspaces"))
    services.datasets.records = []

    def datasets_output():
        return asyncio.run(call_tool_output(dataset_list.dataset_list, {}, services))

    before = datasets_output()
    asyncio.run(call_tool_output(workspace_list.workspace_list, {}, services))
    assert datasets_output() == before


def test_listing_changes_nothing(service, lab):
    before = tree_snapshot(lab.parent)
    for folder in ("", "src", "data", ".config", "empty", "linked-src", "locked"):
        service.list_folder("p1", folder)
    assert tree_snapshot(lab.parent) == before
