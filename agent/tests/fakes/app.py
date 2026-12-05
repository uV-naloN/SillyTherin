"""A real app server over fake services: a scripted model stream, fake kernels, a temporary workspace."""

import asyncio
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from sillytherin_agent import config
from sillytherin_agent.agent import catalog as llm
from sillytherin_agent.agent.models import ModelInfo, ProviderSpec
from sillytherin_agent.api.app import ServerSettings, create_app
from sillytherin_agent.api.pushes import ChatListRegistry, ChatRegistry
from sillytherin_agent.api.sessions import ChatSessions
from sillytherin_agent.bootstrap import (
    AppContainer,
    build_turn_services,
    build_workspace_runtime,
)
from sillytherin_agent.db import engine as db
from sillytherin_agent.features.chat.service import turn
from sillytherin_agent.features.chat.service.session_init import (
    pickers_for,
    switches_for,
)
from sillytherin_agent.features.chat_history.clients import OpenRouterTitleWriter
from sillytherin_agent.features.chat_history.repository import SqlSavedChats
from sillytherin_agent.features.chat_history.service import ChatHistoryService
from sillytherin_agent.features.datasets.models import DatasetsSettings
from sillytherin_agent.features.llm_provider.repository import PickFile
from sillytherin_agent.features.llm_provider.service import LlmProviderService
from sillytherin_agent.features.projects.service import session_project
from sillytherin_agent.features.provider_keys.repository import SqlProviderKeys
from sillytherin_agent.features.provider_keys.service import ProviderKeyService
from sillytherin_agent.shared.clock import utc_now
from tests.conftest import (
    FAKE_OPENAI_KEY,
    FAKE_OPENROUTER_KEY,
    make_panel_actions,
    override_config,
)
from tests.fakes.network import FakeOpenAI, FakeOpenRouter, fake_openai, fake_openrouter
from tests.fakes.scripted_chat_model import (  # noqa: F401 - shared with the socket tests
    HANG,
    ScriptedChatModel,
    text_chunk,
    tool_call_chunk,
)

PORT = 8000
OWN_HOST = f"127.0.0.1:{PORT}"
OWN_PAGE = f"http://{OWN_HOST}"


@pytest.fixture
def keys_sent() -> list[str | None]:
    """The key each reply's model was built with, in order."""
    return []


@pytest.fixture
def model(monkeypatch, keys_sent) -> ScriptedChatModel:
    scripted = ScriptedChatModel()

    def build(_request, api_key=None) -> ScriptedChatModel:
        keys_sent.append(api_key)
        return scripted

    monkeypatch.setattr(turn, "build_chat_model", build)
    model_id = config.settings().model
    catalog = {
        model_id: ModelInfo(
            id=model_id, name="Test model", params=frozenset({"tools", "reasoning"})
        )
    }
    monkeypatch.setattr(llm, "_catalog", catalog)
    return scripted


@pytest.fixture
def services(tmp_path, fake_kernels) -> SimpleNamespace:
    root = tmp_path / "workspaces"
    chats = ChatRegistry(switches_for)
    workspace = build_workspace_runtime(
        root,
        DatasetsSettings(parallel_downloads=0, stall_timeout_seconds=1),
        chats.send,
        build_kernels=lambda **_dependencies: fake_kernels,
    )
    actions = make_panel_actions(
        workspace.notebook, workspace.datasets, panels=workspace.panels, chats=chats
    )
    turn_services = build_turn_services(
        notebook=workspace.notebook,
        datasets=workspace.datasets,
        project_for=partial(session_project, root=root),
        kaggle_status=lambda: actions.kaggle_account.status(),
        looked=actions.looked,
        openrouter_key=partial(actions.provider_keys.key_for, "openrouter"),
        search=actions.search,
    )
    asyncio.run(
        actions.provider_keys.save("openrouter", FAKE_OPENROUTER_KEY)
    )  # replies need a key; tests of the no-key case remove it
    return SimpleNamespace(
        root=root,
        workspace=workspace,
        actions=actions,
        chats=chats,
        panels=workspace.panels,
        notebook=workspace.notebook,
        kernels=workspace.kernels,
        datasets=workspace.datasets,
        run_reply=partial(turn.run_turn, services=turn_services),
    )


@pytest.fixture
def saved_chats(services: SimpleNamespace) -> SqlSavedChats:
    return SqlSavedChats(services.root, utc_now)


@pytest.fixture
def title_writer():
    class ScriptedWriter:
        def __init__(self) -> None:
            self.reply = "Customer churn by region 2025"
            self.error: Exception | None = None
            self.hang = False
            self.calls: list[tuple[str, str]] = []

        async def summarise(self, first_message: str, model: str) -> str:
            self.calls.append((first_message, model))
            if self.hang:
                await asyncio.Future()
            if self.error is not None:
                raise self.error
            return self.reply

    return ScriptedWriter()


@pytest.fixture
def sessions(
    services: SimpleNamespace, saved_chats: SqlSavedChats, title_writer
) -> ChatSessions:
    return ChatSessions(
        services.actions,
        services.run_reply,
        grace_seconds=0.2,
        chat_history=ChatHistoryService(saved_chats, title_writer),
        chat_lists=ChatListRegistry(),
    )


@pytest.fixture
def container(services: SimpleNamespace, sessions: ChatSessions) -> AppContainer:
    return AppContainer(services.workspace, sessions)


@pytest.fixture
def client(container, model, tmp_path):
    app = create_app(ServerSettings(port=PORT, page_dir=tmp_path / "page"), container)
    with TestClient(app, base_url=OWN_PAGE) as test_client:
        yield test_client


def open_tab(client: TestClient, chat_id: str | None = None):
    """A socket from the app's own page; use it as a context manager."""
    path = "/ws/chat" if chat_id is None else f"/ws/chat?chat_id={chat_id}"
    return client.websocket_connect(
        path, headers={"origin": OWN_PAGE, "host": OWN_HOST}
    )


def events_until(socket, event_type: str, limit: int = 200) -> list[dict]:
    """Every event up to and including the first of `event_type`."""
    events = []
    for _ in range(limit):
        event = socket.receive_json()
        events.append(event)
        if event["type"] == event_type:
            return events
    raise AssertionError(f"no {event_type} in {[e['type'] for e in events]}")


def receive_skipping_chat_list(socket) -> dict:
    """The next frame that isn't a `chats.changed` push, which any save or rename can send to every open tab."""
    while True:
        event = socket.receive_json()
        if event["type"] != "chats.changed":
            return event


def send_message(socket, text: str = "hi") -> None:
    socket.send_json(
        {
            "type": "chat.send",
            "text": text,
            "model": config.settings().model,
            "effort": "default",
        }
    )


def next_event_after_probe(socket) -> dict:
    """Send an answer no prompt has, so the next event shows whether anything else arrived before it."""
    socket.send_json({"type": "ask.answer", "ask_id": "probe", "choice": "run"})
    return socket.receive_json()


OPENROUTER_MODELS = [
    {
        "id": "anthropic/claude-sonnet-4.5",
        "name": "Claude Sonnet 4.5",
        "architecture": {"output_modalities": ["text"]},
    },
    {
        "id": "google/gemma-4-31b-it",
        "name": "Gemma 4 31B",
        "architecture": {"output_modalities": ["text"]},
    },
]


@pytest.fixture
def provider_app(tmp_path, fake_kernels, monkeypatch):
    """The real app over both fake providers, with providers wired and no model built in: replies go over real HTTP.

    Keys are not saved and no model is picked; use `app.save_keys(...)` and send a model id.
    """
    root = tmp_path / "workspaces"
    picks_path = tmp_path / "config" / "model-picks.json"
    monkeypatch.setattr(llm, "_catalog", None)
    with (
        fake_openrouter(models=OPENROUTER_MODELS) as openrouter,
        fake_openai(models=["gpt-a", "gpt-b"]) as openai,
    ):
        spec = ProviderSpec(
            "openai", "OpenAI API", "openai-compatible", openai.base_url, "openai"
        )
        override_config(
            monkeypatch,
            openrouter_url=openrouter.base_url,
            providers={"openai": spec},
            model=None,
            picks_file=picks_path,
        )
        keys = ProviderKeyService(SqlProviderKeys(root, utc_now))
        provider = LlmProviderService(
            keys, lambda: {"openai": spec}, PickFile(picks_path)
        )
        chats = ChatRegistry(
            partial(switches_for, llm=provider), partial(pickers_for, llm=provider)
        )
        workspace = build_workspace_runtime(
            root,
            DatasetsSettings(parallel_downloads=0, stall_timeout_seconds=1),
            chats.send,
            build_kernels=lambda **_dependencies: fake_kernels,
        )
        actions = make_panel_actions(
            workspace.notebook,
            workspace.datasets,
            panels=workspace.panels,
            chats=chats,
            provider_keys=keys,
            llm_provider=provider,
        )
        turn_services = build_turn_services(
            notebook=workspace.notebook,
            datasets=workspace.datasets,
            project_for=partial(session_project, root=root),
            kaggle_status=lambda: actions.kaggle_account.status(),
            looked=actions.looked,
            openrouter_key=partial(keys.key_for, "openrouter"),
            search=actions.search,
            llm=provider,
        )
        saved = SqlSavedChats(root, utc_now)
        writer = OpenRouterTitleWriter(
            partial(keys.key_for, "openrouter"), provider.connection_for
        )
        sessions = ChatSessions(
            actions,
            partial(turn.run_turn, services=turn_services),
            grace_seconds=0.2,
            chat_history=ChatHistoryService(saved, writer),
            chat_lists=ChatListRegistry(),
        )
        container = AppContainer(workspace, sessions)
        app = create_app(
            ServerSettings(port=PORT, page_dir=tmp_path / "page"), container
        )
        with TestClient(app, base_url=OWN_PAGE) as test_client:
            yield SimpleNamespace(
                client=test_client,
                openrouter=openrouter,
                openai=openai,
                keys=keys,
                llm=provider,
                saved=saved,
                picks_path=picks_path,
                sessions=sessions,
                save_keys=lambda *names: [
                    asyncio.run(
                        keys.save(
                            name,
                            {
                                "openrouter": FAKE_OPENROUTER_KEY,
                                "openai": FAKE_OPENAI_KEY,
                            }[name],
                        )
                    )
                    for name in names
                ],
            )
    db.close_database(root)


def send_with(socket, text: str, model: str, effort: str = "default") -> None:
    socket.send_json(
        {"type": "chat.send", "text": text, "model": model, "effort": effort}
    )


def model_picker(frame: dict) -> dict:
    """The Model picker of a session.ready or pickers.changed frame."""
    return next(picker for picker in frame["pickers"] if picker["id"] == "model")


def selected_model_ids(frame: dict) -> list[str]:
    return [
        option["id"] for option in model_picker(frame)["options"] if option["selected"]
    ]


def reply_to(tab, text: str, model: str, effort: str = "default") -> list[dict]:
    """Send one message and return every frame up to the end of its reply."""
    send_with(tab, text, model, effort)
    return events_until(tab, "reply.ended")


def posts(fake) -> list:
    """The chat requests a fake provider got, leaving out its model list requests."""
    return [request for request in fake.requests if request.method == "POST"]


@pytest.fixture
def pick_file(tmp_path: Path) -> PickFile:
    """A picks file inside the test's own folder, so no test touches the real config folder."""
    return PickFile(tmp_path / "model-picks.json")


@dataclass
class World:
    service: LlmProviderService
    keys: ProviderKeyService
    openrouter: FakeOpenRouter
    openai: FakeOpenAI

    def save_keys(self, *providers: str) -> None:
        saved = {"openrouter": FAKE_OPENROUTER_KEY, "openai": FAKE_OPENAI_KEY}
        for provider in providers:
            asyncio.run(self.keys.save(provider, saved[provider]))


@pytest.fixture
def world(tmp_path: Path, pick_file: PickFile, monkeypatch: pytest.MonkeyPatch):
    """Both fake providers, a fresh key store with no keys saved, and the service on top of them."""
    root = tmp_path / "workspaces"
    monkeypatch.setattr(llm, "_catalog", None)
    keys = ProviderKeyService(SqlProviderKeys(root, lambda: "2026-01-01T00:00:00Z"))
    with (
        fake_openrouter(models=OPENROUTER_MODELS) as openrouter,
        fake_openai(models=["gpt-a", "gpt-b"]) as openai,
    ):
        spec = ProviderSpec(
            "openai", "OpenAI API", "openai-compatible", openai.base_url, "openai"
        )
        override_config(
            monkeypatch, openrouter_url=openrouter.base_url, providers={"openai": spec}
        )
        yield World(
            LlmProviderService(keys, lambda: {"openai": spec}, pick_file),
            keys,
            openrouter,
            openai,
        )
    db.close_database(root)
