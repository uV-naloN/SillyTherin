"""Saved chats store, ordering, workspace grouping, and history filtering."""

from sqlalchemy import text

from sillytherin_agent.db import engine as db
from sillytherin_agent.features.chat_history.repository import SqlSavedChats
from sillytherin_agent.features.chat_history.rules import (
    ChatRow,
    group_by_workspace,
    stored_entries,
)


class StepClock:
    """Deterministic ISO-8601 UTC clock for ordering tests."""

    def __init__(self, times: list[str]) -> None:
        self._times = iter(times)
        self.last = ""

    def __call__(self) -> str:
        self.last = next(self._times)
        return self.last


def seed_workspace(root, slug: str, name: str) -> None:
    engine = db.database_for(root)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO projects (slug, name, created_at) VALUES (:slug, :name, '2026-01-01T00:00:00Z')"
            ),
            {"slug": slug, "name": name},
        )


def test_chats_are_listed_newest_activity_first(tmp_path) -> None:
    # Baseline: three chats started at t1 < t2 < t3 in one workspace
    root = tmp_path / "workspaces"
    try:
        seed_workspace(root, "alpha", "Alpha")
        clock = StepClock(
            ["2026-01-01T00:00:01Z", "2026-01-01T00:00:02Z", "2026-01-01T00:00:03Z"]
        )
        store = SqlSavedChats(root, clock)
        store.start_chat("alpha", "c1", "First", {"role": "user", "content": "one"})
        store.start_chat("alpha", "c2", "Second", {"role": "user", "content": "two"})
        store.start_chat("alpha", "c3", "Third", {"role": "user", "content": "three"})

        groups = store.list_chat_groups()
        assert [(g.workspace_id, [c.id for c in g.chats]) for g in groups] == [
            ("alpha", ["c3", "c2", "c1"])
        ]
    finally:
        db.close_database(root)


def test_a_finished_reply_moves_its_chat_to_the_top(tmp_path) -> None:
    # Changed: save_turn on the oldest chat at t4
    root = tmp_path / "workspaces"
    try:
        seed_workspace(root, "alpha", "Alpha")
        clock = StepClock(
            [
                "2026-01-01T00:00:01Z",
                "2026-01-01T00:00:02Z",
                "2026-01-01T00:00:03Z",
                "2026-01-01T00:00:04Z",
            ]
        )
        store = SqlSavedChats(root, clock)
        store.start_chat("alpha", "c1", "First", {"role": "user", "content": "one"})
        store.start_chat("alpha", "c2", "Second", {"role": "user", "content": "two"})
        store.start_chat("alpha", "c3", "Third", {"role": "user", "content": "three"})

        store.save_turn(
            "c1",
            0,
            [
                {"role": "user", "content": "one"},
                {"role": "assistant", "content": "reply"},
            ],
        )

        groups = store.list_chat_groups()
        assert [c.id for c in groups[0].chats] == ["c1", "c3", "c2"]
    finally:
        db.close_database(root)


def test_chats_active_in_the_same_second_keep_a_stable_order(tmp_path) -> None:
    # Changed: t2 == t3
    root = tmp_path / "workspaces"
    try:
        seed_workspace(root, "alpha", "Alpha")
        clock = StepClock(
            ["2026-01-01T00:00:01Z", "2026-01-01T00:00:02Z", "2026-01-01T00:00:02Z"]
        )
        store = SqlSavedChats(root, clock)
        store.start_chat("alpha", "c1", "First", {"role": "user", "content": "one"})
        store.start_chat("alpha", "c2", "Second", {"role": "user", "content": "two"})
        store.start_chat("alpha", "c3", "Third", {"role": "user", "content": "three"})

        first_read = [c.id for c in store.list_chat_groups()[0].chats]
        second_read = [c.id for c in store.list_chat_groups()[0].chats]
        assert first_read == ["c3", "c2", "c1"]
        assert second_read == first_read
    finally:
        db.close_database(root)


def test_a_chat_years_old_is_still_listed(tmp_path) -> None:
    # Changed: t1 is from 2019
    root = tmp_path / "workspaces"
    try:
        seed_workspace(root, "alpha", "Alpha")
        clock = StepClock(["2019-03-14T12:00:00Z"])
        store = SqlSavedChats(root, clock)
        store.start_chat(
            "alpha", "old-chat", "Old research", {"role": "user", "content": "hi"}
        )

        groups = store.list_chat_groups()
        assert [c.id for c in groups[0].chats] == ["old-chat"]
    finally:
        db.close_database(root)


def test_opening_a_listed_chat_tab_does_not_change_its_date(tmp_path) -> None:
    # Negative: reading list_chat_groups never updates last_active_at
    root = tmp_path / "workspaces"
    try:
        seed_workspace(root, "alpha", "Alpha")
        clock = StepClock(["2026-01-01T00:00:01Z"])
        store = SqlSavedChats(root, clock)
        store.start_chat("alpha", "c1", "First", {"role": "user", "content": "one"})

        store.list_chat_groups()
        with db.database_for(root).connect() as connection:
            last_active = connection.execute(
                text("SELECT last_active_at FROM chats WHERE slug = 'c1'")
            ).scalar_one()
        assert last_active == "2026-01-01T00:00:01Z"
    finally:
        db.close_database(root)


def test_group_by_workspace_keeps_each_chat_under_its_own_workspace() -> None:
    rows = [
        ChatRow(workspace_id="alpha", workspace_name="Alpha", chat_id="a2", title="A2"),
        ChatRow(workspace_id="alpha", workspace_name="Alpha", chat_id="a1", title="A1"),
        ChatRow(workspace_id="beta", workspace_name="Beta", chat_id="b1", title="B1"),
    ]
    groups = group_by_workspace(rows)
    assert [
        (g.workspace_id, g.workspace_name, [c.id for c in g.chats]) for g in groups
    ] == [
        ("alpha", "Alpha", ["a2", "a1"]),
        ("beta", "Beta", ["b1"]),
    ]


def test_stored_entries_drops_system_prompts() -> None:
    history = [
        {"role": "system", "content": "You are a helper."},
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "Hi"},
    ]
    assert stored_entries(history) == [
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "Hi"},
    ]


# ---- CH-2 Group 1: load a saved chat without changing it


def seed_chat_with_work(store: SqlSavedChats) -> None:
    store.start_chat(
        "alpha", "c1", "First", {"role": "user", "content": "Compare churn by region"}
    )
    store.save_turn(
        "c1",
        0,
        [
            {"role": "user", "content": "Compare churn by region"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "t1",
                        "type": "function",
                        "function": {"name": "run", "arguments": "{}"},
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "t1",
                "content": "north: 4.2%",
                "display_output": "north: 4.2% (shown)",
            },
            {"role": "assistant", "content": "North had 4.2% churn."},
        ],
    )


def test_load_chat_returns_ordered_entries_and_keeps_last_active(tmp_path) -> None:
    # Baseline: chat c1 with a user message, a tool round and an answer; the clock only ticks on writes
    root = tmp_path / "workspaces"
    try:
        seed_workspace(root, "alpha", "Alpha")
        clock = StepClock(["2026-01-01T00:00:01Z", "2026-01-01T00:00:02Z"])
        store = SqlSavedChats(root, clock)
        seed_chat_with_work(store)

        saved = store.load_chat("alpha", "c1")  # changed: read it back

        assert saved is not None
        assert (saved.chat_id, saved.workspace_id, saved.title) == (
            "c1",
            "alpha",
            "First",
        )
        assert [e["role"] for e in saved.entries] == [
            "user",
            "assistant",
            "tool",
            "assistant",
        ]
        assert saved.entries[2]["display_output"] == "north: 4.2% (shown)"
        assert (
            clock.last == "2026-01-01T00:00:02Z"
        )  # reading never asked the clock for a new time
        assert [c.id for c in store.list_chat_groups()[0].chats] == ["c1"]
    finally:
        db.close_database(root)


def test_load_chat_returns_none_for_a_missing_id(tmp_path) -> None:
    root = tmp_path / "workspaces"
    try:
        seed_workspace(root, "alpha", "Alpha")
        store = SqlSavedChats(
            root, StepClock(["2026-01-01T00:00:01Z", "2026-01-01T00:00:02Z"])
        )
        seed_chat_with_work(store)

        assert store.load_chat("alpha", "missing") is None
    finally:
        db.close_database(root)


def test_load_chat_returns_none_for_another_workspace(tmp_path) -> None:
    # Changed: ask for c1 through workspace beta
    root = tmp_path / "workspaces"
    try:
        seed_workspace(root, "alpha", "Alpha")
        seed_workspace(root, "beta", "Beta")
        store = SqlSavedChats(
            root, StepClock(["2026-01-01T00:00:01Z", "2026-01-01T00:00:02Z"])
        )
        seed_chat_with_work(store)

        assert store.load_chat("beta", "c1") is None
        assert store.load_chat("alpha", "c1") is not None  # untouched
    finally:
        db.close_database(root)


# ---- deleting a chat: baseline is workspace alpha with chats a1, a2 (3 messages each) and workspace beta with b1


def seed_three_chats(root) -> SqlSavedChats:
    seed_workspace(root, "alpha", "Alpha")
    seed_workspace(root, "beta", "Beta")
    store = SqlSavedChats(
        root, StepClock([f"2026-01-01T00:00:{n:02d}Z" for n in range(1, 20)])
    )
    for workspace_id, chat_id in (("alpha", "a1"), ("alpha", "a2"), ("beta", "b1")):
        store.start_chat(
            workspace_id, chat_id, f"Chat {chat_id}", {"role": "user", "content": "q"}
        )
        store.save_turn(
            chat_id,
            0,
            [
                {"role": "user", "content": "q"},
                {"role": "assistant", "content": "a"},
                {"role": "user", "content": "q2"},
            ],
        )
    return store


def count_rows(root, table: str) -> int:
    with db.database_for(root).connect() as connection:
        return connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()


def test_delete_chat_removes_the_chat_and_its_messages(tmp_path) -> None:
    root = tmp_path / "workspaces"
    try:
        store = seed_three_chats(root)

        deleted = store.delete_chat("alpha", "a1")  # act

        assert deleted is True
        assert "a1" not in [
            chat.id for group in store.list_chat_groups() for chat in group.chats
        ]
        assert (
            count_rows(root, "chat_messages") == 6
        )  # only a2 and b1 keep their 3 messages
    finally:
        db.close_database(root)


def test_delete_chat_leaves_every_other_chat_and_workspace_alone(tmp_path) -> None:
    root = tmp_path / "workspaces"
    try:
        store = seed_three_chats(root)

        store.delete_chat("alpha", "a1")

        for workspace_id, chat_id in (("alpha", "a2"), ("beta", "b1")):
            assert len(store.load_chat(workspace_id, chat_id).entries) == 3
        assert count_rows(root, "projects") == 2
    finally:
        db.close_database(root)


def test_delete_chat_unknown_id_returns_false(tmp_path) -> None:
    root = tmp_path / "workspaces"
    try:
        store = seed_three_chats(root)

        assert (
            store.delete_chat("alpha", "nope") is False
        )  # changed: the id does not exist

        assert (count_rows(root, "chats"), count_rows(root, "chat_messages")) == (3, 9)
    finally:
        db.close_database(root)


def test_delete_chat_of_another_workspace_returns_false(tmp_path) -> None:
    root = tmp_path / "workspaces"
    try:
        store = seed_three_chats(root)

        assert store.delete_chat("beta", "a1") is False  # changed: a1 belongs to alpha

        assert store.load_chat("alpha", "a1") is not None
    finally:
        db.close_database(root)


def test_delete_chat_twice_is_not_an_error(tmp_path) -> None:
    root = tmp_path / "workspaces"
    try:
        store = seed_three_chats(root)

        first = store.delete_chat("alpha", "a1")
        second = store.delete_chat("alpha", "a1")  # changed: the same chat again

        assert (first, second) == (True, False)
    finally:
        db.close_database(root)
