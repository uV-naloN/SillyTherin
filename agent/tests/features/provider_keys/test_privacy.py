"""Group S — the key never leaks (AC3, AC8). S1 is in tests/api/test_no_leaks.py, S3 in integration/langfuse/."""

import asyncio
import json
import logging
import os
import stat

import pytest
from sqlalchemy import select

from sillytherin_agent import config
from sillytherin_agent.db import engine as db
from sillytherin_agent.features.chat_history.models import chat_messages
from sillytherin_agent.features.notebook.clients import KernelRegistry
from sillytherin_agent.features.notebook.clients.kernels import ContainerMounts
from sillytherin_agent.features.provider_keys.constants import PROVIDER_IDS
from sillytherin_agent.features.provider_keys.repository import SqlProviderKeys
from sillytherin_agent.features.provider_keys.service import ProviderKeyService
from tests.conftest import override_config
from tests.fakes.app import events_until, open_tab, send_message, text_chunk
from tests.features.provider_keys.conftest import NOW

# Baseline: a fake key SECRET-KEY-a1b2… saved for every provider
SECRETS = {provider: f"SECRET-KEY-{provider}-a1b2" for provider in PROVIDER_IDS}
SECRET = SECRETS["openrouter"]


def save_every_key(services) -> None:
    for provider, key in SECRETS.items():
        asyncio.run(services.actions.provider_keys.save(provider, key))


def ask(tab, name: str, payload: dict) -> dict:
    tab.send_json(
        {"type": "panel.action", "request_id": "r1", "name": name, "payload": payload}
    )
    return events_until(tab, "panel.result")[-1]["result"]


def test_s2_key_is_in_no_log_line_even_at_debug(
    client, services, monkeypatch, caplog
) -> None:
    # Changed: list, save, replace, remove, a bad payload, a crash and the startup import, with caplog at DEBUG
    # Then: no log line contains the key
    caplog.set_level(logging.DEBUG)
    with open_tab(client) as tab:
        tab.receive_json()
        ask(tab, "pk_list", {})
        ask(tab, "pk_save", {"provider": "exa", "key": SECRETS["exa"]})
        ask(tab, "pk_save", {"provider": "exa", "key": SECRETS["openai"]})
        ask(tab, "pk_save", {"provider": "exa", "key": f"{SECRETS['groq']} two words"})
        ask(tab, "pk_save", {"provider": "nope", "key": SECRETS["serpapi"]})
        ask(tab, "pk_remove", {"provider": "exa"})

        async def crash(_provider: str, pasted: str) -> None:
            raise RuntimeError(f"disk said no about {pasted}")

        monkeypatch.setattr(services.actions.provider_keys, "save", crash)
        ask(tab, "pk_save", {"provider": "groq", "key": SECRETS["groq"]})
    services.actions.provider_keys.import_env_key_once(f"{SECRET} with a space")

    assert not [key for key in SECRETS.values() if key in caplog.text]
    assert SECRET not in caplog.text


def test_s4_key_is_not_reachable_from_notebook_code(root, monkeypatch) -> None:
    # Changed: the notebook kernel's environment and mounts
    # Then: no key in the environment; the database outside every mount
    monkeypatch.setenv("OPENROUTER_API_KEY", SECRET)
    mounts = ContainerMounts(
        root / "p1" / "files", root / ".kernels" / "p1", root / ".dataset-pool"
    )
    arguments = KernelRegistry().run_arguments(
        "rc-kernel-x", "p1", mounts, (1, 2, 3, 4, 5)
    )

    assert SECRET not in " ".join(arguments)
    assert str(db.database_path(root)) not in " ".join(arguments)


def test_s5_key_is_not_in_saved_chats(client, services, model) -> None:
    # Changed: a full reply, then read the stored messages
    # Then: no stored message contains the key
    save_every_key(services)
    model.scripts.append([text_chunk("Hello")])
    with open_tab(client) as tab:
        tab.receive_json()
        send_message(tab, "hi")
        events_until(tab, "reply.ended")
    with db.database_for(services.root).connect() as connection:
        stored = json.dumps(
            [list(row) for row in connection.execute(select(chat_messages.c.entry))],
            default=str,
        )

    assert "hi" in stored
    assert not [key for key in SECRETS.values() if key in stored]


def test_s6_a_foreign_origin_cannot_list_or_save_keys(client, services) -> None:
    # Changed: a socket opened from another origin
    # Then: the guard refuses it before any pk_ action
    from starlette.websockets import WebSocketDisconnect

    save_every_key(services)
    with (
        pytest.raises(WebSocketDisconnect) as refused,
        client.websocket_connect(
            "/ws/chat",
            headers={"origin": "https://evil.example", "host": "127.0.0.1:8000"},
        ) as tab,
    ):
        tab.send_json(
            {
                "type": "panel.action",
                "request_id": "r1",
                "name": "pk_list",
                "payload": {},
            }
        )
        tab.receive_json()

    assert refused.value.code == 1008


def test_s7_service_repository_and_config_repr_do_not_show_keys(
    root, monkeypatch
) -> None:
    # Changed: repr() of the service, repository and config
    # Then: no key in the text
    repository = SqlProviderKeys(root, lambda: NOW)
    service = ProviderKeyService(repository)
    asyncio.run(service.save("openrouter", SECRET))
    override_config(monkeypatch, openrouter_api_key=SECRET)

    shown = " ".join(repr(thing) for thing in (service, repository, config.settings()))
    assert SECRET not in shown
    assert not [key for key in SECRETS.values() if key in shown]


def test_s8_database_files_are_owner_only(root) -> None:
    # Changed: sillytherin.db, -wal and -shm, also when they were 0644 before
    # Then: mode 0600 after the database opens
    root.mkdir(parents=True)
    database_file = db.database_path(root)
    database_file.write_bytes(b"")
    database_file.chmod(0o644)
    wal = database_file.with_name(database_file.name + "-wal")
    wal.write_bytes(b"")
    wal.chmod(0o644)
    previous_umask = os.umask(0)
    try:
        db.database_for(root)
    finally:
        os.umask(previous_umask)

    for suffix in ("", "-wal", "-shm"):
        sidecar = database_file.with_name(database_file.name + suffix)
        if sidecar.exists():
            assert stat.S_IMODE(sidecar.stat().st_mode) == 0o600, sidecar.name


def test_s9_a_failed_reply_never_shows_the_key(
    client, services, model, sessions
) -> None:
    # Changed: the model's error text contains the key
    # Then: the shown and saved reply has dots in its place
    asyncio.run(services.actions.provider_keys.save("openrouter", SECRET))
    model.scripts.append([RuntimeError(f"401 Unauthorized for key {SECRET}")])
    with open_tab(client) as tab:
        chat_id = tab.receive_json()["chat_id"]
        send_message(tab)
        shown = events_until(tab, "reply.ended")[-1]["text"]
    saved = sessions.resume(chat_id)

    assert shown == "Error: 401 Unauthorized for key ••••"
    assert SECRET not in json.dumps(saved.state.get("history"))
