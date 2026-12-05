"""Shared pieces for the engine tests: a model catalog and a chat that is ready for a message."""

import asyncio
from dataclasses import dataclass
from functools import partial
from types import SimpleNamespace

import pytest

from sillytherin_agent.agent import catalog as llm
from sillytherin_agent.agent.models import ModelInfo
from sillytherin_agent.bootstrap import build_turn_services, chosen_tools
from sillytherin_agent.features.chat.schemas import ModelSelection, UserMessage
from sillytherin_agent.features.chat.service import turn
from sillytherin_agent.features.chat.service.session_init import (
    HISTORY_KEY,
    PICKS_KEY,
    SETTINGS_KEY,
)
from sillytherin_agent.features.chat.service.turn import (
    TurnRunner,
    TurnServices,
    TurnViews,
    run_turn,
)
from sillytherin_agent.features.datasets.tools.describe import ChatLooks
from sillytherin_agent.features.kaggle.models import KaggleAccountStatus
from sillytherin_agent.features.notebook.service import NotebookService
from sillytherin_agent.features.projects.constants import PROJECT_KEY
from sillytherin_agent.features.web.tools import web_search
from tests.conftest import FAKE_OPENROUTER_KEY
from tests.fakes.chat import (
    FakeAnswerView,
    FakeAsker,
    FakeChatState,
    FakeProgressView,
    in_chat,
)
from tests.fakes.scripted_chat_model import ScriptedChatModel
from tests.fakes.tool_calls import FakeSearch

THINKS_AND_TOOLS = "a/b"
TOOLS_ONLY = "c/tools"
PLAIN = "d/plain"
EVERY_SWITCH_ON = {"show_thinking": True, "web_search": True, "notebook": True}


@pytest.fixture
def catalog(monkeypatch) -> None:
    models = {
        THINKS_AND_TOOLS: ModelInfo(
            id=THINKS_AND_TOOLS, name="A B", params=frozenset({"reasoning", "tools"})
        ),
        TOOLS_ONLY: ModelInfo(id=TOOLS_ONLY, name="Tools", params=frozenset({"tools"})),
        PLAIN: ModelInfo(id=PLAIN, name="Plain", params=frozenset()),
    }
    monkeypatch.setattr(llm, "_catalog", models)


def ready_chat(
    settings: dict | None = None, model: str = THINKS_AND_TOOLS, effort: str = "high"
) -> FakeChatState:
    """A chat whose history holds the system prompt, with these picks and Settings."""
    chat = FakeChatState()
    chat.set(HISTORY_KEY, [{"role": "system", "content": "You are a test assistant."}])
    chat.set(PICKS_KEY, ModelSelection(model=model, effort=effort))
    chat.set(SETTINGS_KEY, dict(settings if settings is not None else EVERY_SWITCH_ON))
    return chat


@dataclass
class TurnRun:
    """One turn's views, as the test reads them afterwards."""

    chat: FakeChatState
    answer: FakeAnswerView
    progress: FakeProgressView


@dataclass
class SwappableTurnServices:
    """The turn's services, built from parts a test can swap one at a time (notebook, datasets, project, looks)."""

    notebook: object
    datasets: object
    project_for: object
    kaggle_status: object
    looked: ChatLooks
    select_tools: object

    def __getattr__(self, name: str) -> object:
        return getattr(self.build(), name)

    def build(self) -> TurnServices:
        return build_turn_services(
            notebook=self.notebook,
            datasets=self.datasets,
            project_for=self.project_for,
            kaggle_status=self.kaggle_status,
            looked=self.looked,
            select_tools=self.select_tools,
            openrouter_key=lambda: FAKE_OPENROUTER_KEY,
            search=FakeSearch(),
        )


@pytest.fixture
def turn_services(fake_kernels, tmp_path) -> SwappableTurnServices:
    return SwappableTurnServices(
        notebook=NotebookService(fake_kernels, root=tmp_path),
        datasets=SimpleNamespace(take_notes=lambda _session_id: None),
        project_for=lambda chat: chat.get(PROJECT_KEY) or "p1",
        kaggle_status=lambda: KaggleAccountStatus("disconnected"),
        looked=ChatLooks(),
        select_tools=chosen_tools,
    )


@pytest.fixture
def turn_runner(turn_services: SwappableTurnServices) -> partial:
    return partial(run_turn, services=turn_services)


@pytest.fixture
def run_one_turn(turn_runner: partial) -> partial:
    return partial(run_test_turn, default_runner=turn_runner)


@pytest.fixture
def scripted(monkeypatch, catalog) -> ScriptedChatModel:
    """The model every turn gets; no background download notes unless a test adds one."""
    model = ScriptedChatModel()
    monkeypatch.setattr(turn, "build_chat_model", lambda _request, _api_key=None: model)
    return model


@pytest.fixture
def searches(monkeypatch) -> list[dict]:
    """web_search answers from here instead of the web, and remembers its arguments."""
    seen: list[dict] = []

    async def fake_search(query: str, runtime: object) -> tuple[str, str]:
        seen.append({"query": query})
        return "Result: https://found.example/page", "2 results"

    monkeypatch.setattr(web_search.web_search, "coroutine", fake_search)
    return seen


def run_test_turn(
    chat: FakeChatState | None = None,
    text: str = "hi",
    *,
    default_runner: TurnRunner,
    run_reply: TurnRunner | None = None,
) -> TurnRun:
    chat = chat or ready_chat()
    picks = chat.get(PICKS_KEY)
    answer, progress = FakeAnswerView(), FakeProgressView()
    views = TurnViews(
        answer=answer, progress=progress, asker=FakeAsker(answer=None), settings=None
    )
    with in_chat(chat):
        asyncio.run(
            (run_reply or default_runner)(
                chat,
                UserMessage(text=text, model=picks.model, effort=picks.effort),
                views,
            )
        )
    return TurnRun(chat, answer, progress)


def history_of(run: TurnRun) -> list[dict]:
    return run.chat.get(HISTORY_KEY)
