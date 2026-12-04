"""Read the local configuration when the application first needs it."""

import os
import sys
import tomllib
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import load_dotenv

if TYPE_CHECKING:
    from sillytherin_agent.agent.models import ProviderSpec

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class AppConfig:
    openrouter_url: str
    openrouter_api_key: str | None = field(repr=False)
    model: (
        str | None
    )  # an OpenRouter model id picked at the start while nothing is remembered; None = nothing is picked for the user
    system_prompt: str
    effort_levels: dict[str, str]
    effort_default: str
    search_enabled: bool
    search_max_results: int
    search_timeout_seconds: float
    tool_max_rounds: int
    read_page_max_chars: int
    dataset_max_results: int
    datasets_min_free_disk_mb: int
    datasets_ask_above_mb: int
    datasets_max_files: int
    datasets_parallel_downloads: int
    datasets_stall_timeout_seconds: int
    kaggle_token_file: Path
    kaggle_signin_timeout_seconds: int
    workspaces_dir: Path
    database_file: str
    cell_timeout_seconds: int
    max_output_chars: int
    max_image_kb: int
    kernel_idle_minutes: int
    model_auto_run: bool
    risky_code_needs_approval: bool
    notebook_read_max_chars: int
    docker_image: str
    docker_memory: str
    docker_cpus: float
    docker_pids_limit: int
    picks_file: Path = Path(
        "~/.config/sillytherin/model-picks.json"
    )  # the model and effort last sent in each workspace
    providers: "dict[str, ProviderSpec]" = field(
        default_factory=dict
    )  # model providers besides OpenRouter, by id


# Thinking effort levels: OpenRouter level -> label shown in the settings panel
ALLOWED_LEVELS = {"default", "off", "minimal", "low", "medium", "high", "xhigh", "max"}


def check_levels(levels: dict[str, str]) -> None:
    """Fail at startup if config.toml names a level OpenRouter doesn't know."""
    unknown = set(levels) - ALLOWED_LEVELS
    if unknown:
        raise ValueError(
            f"config.toml [thinking.levels]: unknown level(s) {sorted(unknown)}. "
            f"Allowed: {sorted(ALLOWED_LEVELS)}"
        )
    if not levels:
        raise ValueError("config.toml [thinking.levels] is empty.")


def read_providers(tables: dict) -> "dict[str, ProviderSpec]":
    """The `[providers.<id>]` tables as provider specs; each key is the provider's own row in the saved keys."""
    from sillytherin_agent.agent.models import (
        ProviderSpec,  # imported here: config is a lower layer than the agent
    )

    return {
        provider_id: ProviderSpec(
            id=provider_id,
            label=table["label"],
            kind=table["kind"],
            base_url=table["base_url"],
            key_id=provider_id,
        )
        for provider_id, table in tables.items()
    }


@cache
def settings() -> AppConfig:
    load_dotenv(ROOT / ".env")
    with (ROOT / "config.toml").open("rb") as config_file:
        values = tomllib.load(config_file)

    effort_levels = values["thinking"]["levels"]
    check_levels(effort_levels)
    effort_default = values["thinking"].get("default", "default")
    if effort_default not in effort_levels:
        effort_default = next(iter(effort_levels))

    search = values.get("web_search", {})
    datasets = values.get("datasets", {})
    kaggle = values.get("kaggle", {})
    picks = values.get("picks", {})
    config_home = Path(os.getenv("XDG_CONFIG_HOME") or "~/.config").expanduser()
    notebook = values.get("notebook", {})
    docker = notebook.get("docker", {})
    return AppConfig(
        openrouter_url=values["openrouter"]["base_url"],
        openrouter_api_key=os.getenv("OPENROUTER_API_KEY"),
        model=os.getenv("OPENROUTER_MODEL") or values["openrouter"].get("model"),
        system_prompt=values["chat"]["system_prompt"],
        effort_levels=effort_levels,
        effort_default=effort_default,
        search_enabled=search.get("enabled", True),
        search_max_results=search.get("max_results", 5),
        search_timeout_seconds=search.get("timeout_seconds", 10),
        tool_max_rounds=search.get("max_rounds", 4),
        read_page_max_chars=search.get("read_page_max_chars", 8000),
        dataset_max_results=values.get("dataset_search", {}).get("max_results", 8),
        datasets_min_free_disk_mb=datasets.get("min_free_disk_mb", 0),
        datasets_ask_above_mb=datasets.get("ask_above_mb", 200),
        datasets_max_files=datasets.get("max_files", 500),
        datasets_parallel_downloads=datasets.get("parallel_downloads", 2),
        datasets_stall_timeout_seconds=datasets.get("stall_timeout_seconds", 120),
        kaggle_token_file=Path(
            kaggle.get(
                "token_file", config_home / "sillytherin" / "kaggle-account.json"
            )
        ).expanduser(),
        kaggle_signin_timeout_seconds=kaggle.get("signin_timeout_seconds", 600),
        workspaces_dir=ROOT / notebook.get("workspaces_dir", "workspaces"),
        database_file=notebook.get("database_file", "sillytherin.db"),
        cell_timeout_seconds=notebook.get("cell_timeout_seconds", 60),
        max_output_chars=notebook.get("max_output_chars", 20000),
        max_image_kb=notebook.get("max_image_kb", 1024),
        kernel_idle_minutes=notebook.get("kernel_idle_minutes", 30),
        model_auto_run=notebook.get("model_auto_run", True),
        risky_code_needs_approval=notebook.get("risky_code_needs_approval", True),
        notebook_read_max_chars=notebook.get("read_max_chars", 12000),
        docker_image=docker.get("image", "sillytherin-kernel:1"),
        docker_memory=docker.get("memory", "2g"),
        docker_cpus=docker.get("cpus", 2),
        docker_pids_limit=docker.get("pids_limit", 256),
        picks_file=Path(
            picks.get("file", config_home / "sillytherin" / "model-picks.json")
        ).expanduser(),
        providers=read_providers(values.get("providers", {})),
    )


def workspace_root(root: Path | None) -> Path:
    return settings().workspaces_dir if root is None else root


# Files the project's own code writes that count as datasets: each has a load-code reader in the panel
CREATED_DATA_EXTENSIONS: tuple[str, ...] = (
    ".csv",
    ".tsv",
    ".json",
    ".jsonl",
    ".parquet",
    ".xlsx",
    ".xls",
    ".csv.gz",
    ".tsv.gz",
)

# 3.11 is the oldest with the asyncio features the download queue uses; 3.14 the newest tested
PYTHON_MIN = (3, 11)
PYTHON_MAX = (3, 14)


def setup_problems(version: tuple[int, ...] = tuple(sys.version_info[:2])) -> list[str]:
    """What stops the app from starting, as steps a new user can follow."""
    problems = []
    if not PYTHON_MIN <= tuple(version[:2]) <= PYTHON_MAX:
        problems.append(
            f"Python {version[0]}.{version[1]} isn't supported; use {PYTHON_MIN[0]}.{PYTHON_MIN[1]}-{PYTHON_MAX[0]}.{PYTHON_MAX[1]}. "
            "Run scripts/setup.sh (see README, Setup), then start the app from .venv."
        )
    return problems


def check_setup() -> None:
    """Stop at startup with clear steps instead of a stack trace deep inside a library."""
    problems = setup_problems()
    if problems:
        raise SystemExit("SillyTherin can't start:\n- " + "\n- ".join(problems))


LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def check_local_host(host: str) -> None:
    """Refuse to serve the app beyond this PC: anyone who reaches it could run code."""
    if host not in LOCAL_HOSTS:
        raise RuntimeError(
            f"SillyTherin runs notebook code, so it only serves localhost (got host {host!r}). "
            "Start it without --host, or add login first."
        )
