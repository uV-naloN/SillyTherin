"""Shared test helpers for the notebook workspace."""

import os
import time
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import httpx
import nbformat
import pytest

from sillytherin_agent import config
from sillytherin_agent.api.dispatch import PanelActions
from sillytherin_agent.api.pushes import ChatRegistry, PanelRegistry
from sillytherin_agent.features.app_settings.repository import SqlAppSettings
from sillytherin_agent.features.app_settings.service import AppSettings
from sillytherin_agent.features.chat.service.session_init import switches_for
from sillytherin_agent.features.datasets.clients.kaggle import KaggleDatasetDownloads
from sillytherin_agent.features.datasets.service.downloads import DatasetService
from sillytherin_agent.features.datasets.tools.describe import ChatLooks
from sillytherin_agent.features.kaggle.clients.my_datasets import MyKaggleDatasets
from sillytherin_agent.features.kaggle.repository import TokenFile
from sillytherin_agent.features.kaggle.service import KaggleAccountService
from sillytherin_agent.features.llm_provider.service import LlmProviderService
from sillytherin_agent.features.notebook.clients.bindings import missing_global_name
from sillytherin_agent.features.notebook.models import NotebookBindings, RunResult
from sillytherin_agent.features.notebook.service import NotebookService
from sillytherin_agent.features.provider_keys.repository import SqlProviderKeys
from sillytherin_agent.features.provider_keys.service import ProviderKeyService
from sillytherin_agent.features.web.service import SearchService
from tests.fakes.kaggle import FakeListener

FAKE_OPENROUTER_KEY = (
    "fake-openrouter-key-0000"  # what replies are sent with in tests; never a real key
)
FAKE_OPENAI_KEY = "fake-openai-key-0000"  # what OpenAI replies are sent with in tests; never a real key

os.environ.setdefault(
    "OPENROUTER_MODEL", "anthropic/claude-sonnet-4.5"
)  # most tests need a model picked at the start; a .env value wins

pytest_plugins = ("tests.fakes.app", "tests.fakes.agent")


class FakeKernels:
    """Stands in for KernelRegistry: no Docker, records what would run."""

    def __init__(self):
        self.executed: list[str] = []
        self.validated: list[str] = []
        self.count = 0
        self.results: dict[str, tuple[str, list]] = {}  # code -> (status, outputs)
        self.vars: list[str] | None = []
        self.bindings: NotebookBindings | None = NotebookBindings({}, [], False)
        self.compilation_error: Exception | None = None
        self.state = "idle"
        self.kernel_generation = uuid4().hex

    def status(self, project_id):
        return self.state

    def generation(self, project_id: str) -> str | None:
        return self.kernel_generation

    async def execute(self, project_id, code, on_output, files_dir=None):
        self.executed.append(code)
        self.count += 1
        status, outputs = self.results.get(
            code,
            (
                "done",
                [
                    nbformat.v4.new_output(
                        "execute_result",
                        {"text/plain": f"ran {code}"},
                        execution_count=self.count,
                    )
                ],
            ),
        )
        for out in outputs:
            await on_output(out)
        error = next(
            (output for output in outputs if output.output_type == "error"), {}
        )
        return RunResult(
            status,
            self.count,
            list(outputs),
            error.get("ename"),
            self.kernel_generation,
            missing_global_name(error.get("ename"), error.get("evalue")),
        )

    async def variables(self, project_id):
        return self.vars

    async def notebook_bindings(self, project_id: str) -> NotebookBindings | None:
        if self.state != "idle":
            return None
        if self.vars is None:
            return None
        if self.bindings == NotebookBindings({}, [], False):
            return NotebookBindings({}, self.vars, False)
        return self.bindings

    async def validate_cell_source(
        self, project_id: str, files_dir: Path, source: str
    ) -> None:
        self.validated.append(source)
        if self.compilation_error is not None:
            raise self.compilation_error

    async def cleanup_leftovers(self) -> None:
        pass

    async def stop_all(self) -> None:
        pass

    async def interrupt(self, project_id):
        pass

    async def restart(self, project_id, files_dir):
        self.count = 0
        self.kernel_generation = uuid4().hex
        self.vars = []
        self.bindings = NotebookBindings({}, [], False)


def _docker_ready() -> str | None:
    """None when Docker and the kernel image are ready, else why not."""
    import subprocess

    from sillytherin_agent import config

    try:
        if (
            subprocess.run(
                ["docker", "info"], capture_output=True, timeout=15, check=False
            ).returncode
            != 0
        ):
            return "Docker isn't running (start Docker Desktop)"
        if (
            subprocess.run(
                ["docker", "image", "inspect", config.settings().docker_image],
                capture_output=True,
                timeout=15,
                check=False,
            ).returncode
            != 0
        ):
            return (
                f"kernel image {config.settings().docker_image} not built (see README)"
            )
    except (OSError, subprocess.TimeoutExpired):
        return "Docker isn't installed"
    return None


def pytest_collection_modifyitems(config, items):
    docker_items = [i for i in items if i.get_closest_marker("docker")]
    if not docker_items:
        return
    reason = _docker_ready()
    if reason:
        for item in docker_items:
            item.add_marker(pytest.mark.skip(reason=reason))


@pytest.fixture(autouse=True)
def close_workspace_databases():
    """Each test's tmp_path workspace gets its own SQLite engine; close them all after the test."""
    from sillytherin_agent.db.engine import close_all_databases

    yield
    close_all_databases()


@pytest.fixture
def fake_kernels():
    return FakeKernels()


@pytest.fixture
def service_factory(fake_kernels):
    def make(root):
        return NotebookService(fake_kernels, root=root)

    return make


# ---- dataset download helpers -----------------------------------------


async def fake_lookup(host: str) -> list[str]:
    """Stands in for datasets.sources.lookup_host: IP literals as is, names -> a public address."""
    import ipaddress

    try:
        return [str(ipaddress.ip_address(host))]
    except ValueError:
        return ["93.184.216.34"]


def catalog_client(handler):
    """An httpx client whose requests go to `handler` (no network)."""
    import httpx

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


class FakeFreeDisk:
    """Free disk as a mutable callable; tests lower `free` between chunks."""

    def __init__(self, free: int):
        self.free = free

    def __call__(self, path) -> int:
        return self.free


class FakeChats:
    """Captures chat messages a background job sends: (session_id, text)."""

    def __init__(self, open_sessions=("s1",)):
        self.open = set(open_sessions)
        self.sent: list[tuple[str, str]] = []

    async def send(self, session_id: str, text: str) -> bool:
        if session_id not in self.open:
            return False
        self.sent.append((session_id, text))
        return True


class FakeDatasetService:
    """Stands in for DatasetService in tool tests: records calls, returns canned DTOs."""

    def __init__(self):
        self.calls: list[tuple] = []
        self.started = None  # DownloadStarted to return from request()
        self.records: list = []  # DatasetRecordView list for list_for_model()
        self.error = None  # WorkspaceError to raise from request()

    async def request(
        self,
        project_id,
        session_id,
        ref,
        files=None,
        update=False,
        *,
        approve,
        pasted_links=frozenset(),
    ):
        self.calls.append(("request", project_id, session_id, ref, files, update))
        self.pasted_links = pasted_links
        if self.error:
            raise self.error
        return self.started

    def list_for_model(self, project_id):
        self.calls.append(("list", project_id))
        return self.records

    def needs_description(self, project_id):
        """Records with describe "write" (no call recorded: it's a read-only check)."""
        return [r for r in self.records if r.get("describe") == "write"]

    def project_refs(self, project_id):
        """ref -> record, for records that carry a `ref` (catalog downloads)."""
        return {r["ref"]: r for r in self.records if r.get("ref")}

    def describe(self, project_id, dataset_id):
        self.calls.append(("describe", project_id, dataset_id))
        return next(r for r in self.records if r["dataset_id"] == dataset_id)

    async def delete(self, project_id, dataset_id):
        self.calls.append(("delete", project_id, dataset_id))
        return {"deleted": dataset_id, "freed_bytes": 0}


def make_panel_actions(
    notebook: NotebookService,
    datasets: DatasetService,
    *,
    panels: PanelRegistry | None = None,
    chats: ChatRegistry | None = None,
    kaggle_lister: MyKaggleDatasets | None = None,
    provider_keys: ProviderKeyService | None = None,
    llm_provider: LlmProviderService | None = None,
) -> PanelActions:
    chats = chats or ChatRegistry(switches_for)
    kaggle_account = KaggleAccountService(
        token_file=TokenFile(notebook.root.parent / "kaggle.json"),
        http_factory=httpx.AsyncClient,
        listener_factory=FakeListener,
        signin_timeout_seconds=1,
        now=time.monotonic,
        on_change=chats.refresh_settings,
    )
    provider_keys = provider_keys or ProviderKeyService(
        SqlProviderKeys(notebook.root, lambda: "2026-01-01T00:00:00Z")
    )
    return PanelActions(
        notebook,
        datasets,
        panels or PanelRegistry(),
        chats,
        ChatLooks(),
        kaggle_account,
        kaggle_lister or MyKaggleDatasets(kaggle_account, httpx.AsyncClient),
        KaggleDatasetDownloads(kaggle_account, httpx.AsyncClient),
        lambda _url: True,
        provider_keys,
        SearchService(
            AppSettings(SqlAppSettings(notebook.root)), provider_keys, lambda: 5
        ),
        llm_provider,
    )


def override_config(monkeypatch: pytest.MonkeyPatch, **values: object) -> None:
    configured = replace(config.settings(), **values)
    monkeypatch.setattr(config, "settings", lambda: configured)
