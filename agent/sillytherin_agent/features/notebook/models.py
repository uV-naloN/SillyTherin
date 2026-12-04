"""Notebook projects, kernels, and panel data."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from nbformat import NotebookNode

from sillytherin_agent import config

RunStatus = Literal["done", "error", "interrupted", "timeout"]


@dataclass
class RunResult:
    status: RunStatus
    execution_count: int | None
    outputs: list[NotebookNode] = field(
        default_factory=list
    )  # nbformat outputs, ready to save
    error_name: str | None = None
    kernel_generation: str | None = None
    missing_name: str | None = None


@dataclass(frozen=True)
class NotebookBindings:
    """Metadata from the live notebook namespace, without values."""

    modules: dict[str, str]  # public alias to dotted module name
    variables: list[str]  # public names other than module aliases
    truncated: bool  # some names were omitted, not confirmed absent


@dataclass
class DockerSettings:
    image: str = field(default_factory=lambda: config.settings().docker_image)
    memory: str = field(default_factory=lambda: config.settings().docker_memory)
    cpus: float = field(default_factory=lambda: config.settings().docker_cpus)
    pids_limit: int = field(default_factory=lambda: config.settings().docker_pids_limit)


@dataclass
class ContainerMounts:
    """Host folders bound into a kernel container."""

    files_dir: Path  # → /work, read-write
    conn_dir: Path  # → /conn, read-only
    dataset_view_dir: (
        Path  # → /.dataset-pool, read-only; only the project's own datasets
    )
