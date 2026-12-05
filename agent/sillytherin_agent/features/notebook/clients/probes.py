"""Silent user_expressions probes against a running Jupyter kernel (bindings and syntax compilation)."""

import asyncio
import base64
import queue
import time
from typing import Protocol

from sillytherin_agent.features.notebook.clients.bindings import (
    BINDINGS_EXPR,
    decode_notebook_bindings,
)
from sillytherin_agent.features.notebook.models import NotebookBindings
from sillytherin_agent.shared.errors import (
    CellCompilationError,
    ErrorCode,
    WorkspaceError,
)

PROBE_TIMEOUT_SECONDS = 1.0
PREFLIGHT_TIMEOUT_SECONDS = 5.0


class _KernelHandle(Protocol):
    client: object
    state: str
    last_used: float
    lock: asyncio.Lock


async def probe_bindings(kernel: _KernelHandle | None) -> NotebookBindings | None:
    if not kernel or kernel.state != "idle" or kernel.lock.locked():
        return None
    async with kernel.lock:
        if kernel.state != "idle":
            return None
        deadline = time.monotonic() + PROBE_TIMEOUT_SECONDS
        message_id = kernel.client.execute(  # type: ignore[attr-defined]
            "",
            silent=True,
            store_history=False,
            allow_stdin=False,
            user_expressions={"bindings": BINDINGS_EXPR},
        )
        try:
            while time.monotonic() < deadline:
                remaining = deadline - time.monotonic()
                reply = await asyncio.wait_for(
                    kernel.client.get_shell_msg(timeout=remaining), timeout=remaining
                )  # type: ignore[attr-defined]
                if reply.get("parent_header", {}).get("msg_id") == message_id:
                    kernel.last_used = time.monotonic()
                    return decode_notebook_bindings(
                        reply.get("content", {})
                        .get("user_expressions", {})
                        .get("bindings", {})
                    )
        except (TimeoutError, queue.Empty, ValueError, KeyError):
            return None
    return None


async def compile_cell_source(kernel: _KernelHandle, source: str) -> None:
    encoded_source = base64.b64encode(source.encode("utf-8")).decode("ascii")
    expression = (
        "compile(get_ipython().input_transformer_manager.transform_cell("
        f"__import__('base64').b64decode('{encoded_source}').decode('utf-8')),"
        "'<assistant cell>', 'exec', flags=get_ipython().compile.flags, dont_inherit=True) is not None"
    )
    async with kernel.lock:
        if kernel.state != "idle":
            raise WorkspaceError(
                ErrorCode.KERNEL_DEAD, "The notebook kernel is busy; try again."
            )
        message_id = kernel.client.execute(  # type: ignore[attr-defined]
            "",
            silent=True,
            store_history=False,
            allow_stdin=False,
            user_expressions={"compiled": expression},
        )
        deadline = time.monotonic() + PREFLIGHT_TIMEOUT_SECONDS
        try:
            while time.monotonic() < deadline:
                remaining = deadline - time.monotonic()
                reply = await asyncio.wait_for(
                    kernel.client.get_shell_msg(timeout=remaining), timeout=remaining
                )  # type: ignore[attr-defined]
                if reply.get("parent_header", {}).get("msg_id") != message_id:
                    continue
                result = (
                    reply.get("content", {})
                    .get("user_expressions", {})
                    .get("compiled", {})
                )
                if (
                    result.get("status") == "ok"
                    and result.get("data", {}).get("text/plain") == "True"
                ):
                    kernel.last_used = time.monotonic()
                    return
                if result.get("status") == "error" and result.get("ename") in {
                    "SyntaxError",
                    "IndentationError",
                    "TabError",
                }:
                    diagnostic = str(
                        result.get("evalue", "Invalid Python syntax")
                    ).splitlines()[0][:200]
                    raise CellCompilationError(diagnostic) from None
                raise WorkspaceError(
                    ErrorCode.KERNEL_DEAD, "Could not verify this notebook cell."
                )
        except (TimeoutError, queue.Empty) as error:
            raise WorkspaceError(
                ErrorCode.KERNEL_DEAD, "Could not verify this notebook cell in time."
            ) from error
        raise WorkspaceError(
            ErrorCode.KERNEL_DEAD, "Could not verify this notebook cell in time."
        )
