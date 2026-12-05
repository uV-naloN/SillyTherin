"""The FastAPI app: the chat page, its files and the chat socket."""

from __future__ import annotations

import asyncio
import subprocess
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import FastAPI, Query, Request, Response, WebSocket
from fastapi.responses import FileResponse, PlainTextResponse

from sillytherin_agent.api.connection import serve_chat
from sillytherin_agent.api.guard import is_allowed_host

if TYPE_CHECKING:
    from sillytherin_agent.bootstrap import AppContainer, WorkspaceRuntime

ServerLifespan = Callable[[], AbstractAsyncContextManager[None]]


@dataclass(frozen=True)
class ServerSettings:
    """The settings the web server is started with."""

    port: int
    page_dir: Path  # the built page; empty until the page exists
    extra_origins: frozenset[str] = frozenset()  # the Vite dev page, only with --dev
    workspace_dir: Path | None = (
        None  # the folder JupyterLab is opened on; None lists the project's files
    )


# The page may only run its own scripts and talk to this server
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "font-src 'self'; img-src 'self' data:; connect-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)


NO_PAGE_YET = "The SillyTherin page isn't built yet."


def start_workspace_cleanup(
    workspace: WorkspaceRuntime,
) -> tuple[asyncio.Task[None], ...]:
    """Remove resources left by an earlier run without delaying app startup."""
    return (
        asyncio.create_task(workspace.kernels.cleanup_leftovers()),
        asyncio.create_task(workspace.datasets.startup_cleanup()),
    )


async def stop_kernels(workspace: WorkspaceRuntime) -> None:
    try:
        await workspace.kernels.stop_all()
    except (OSError, subprocess.TimeoutExpired):
        pass  # Docker is gone or stuck: startup cleanup removes them on the next start


def reject_disallowed_host(
    request: Request, settings: ServerSettings
) -> Response | None:
    if is_allowed_host(request.headers.get("host"), settings.port):
        return None
    return PlainTextResponse("Unknown host.", status_code=400)


async def serve_page(request: Request, settings: ServerSettings) -> Response:
    refused = reject_disallowed_host(request, settings)
    if refused is not None:
        return refused
    index = settings.page_dir / "index.html"
    if not index.is_file():
        return PlainTextResponse(NO_PAGE_YET, status_code=404)
    # A rebuild replaces the hashed asset paths in this document. Revalidate it on each navigation.
    return FileResponse(
        index,
        headers={
            "Content-Security-Policy": CONTENT_SECURITY_POLICY,
            "Cache-Control": "no-cache",
        },
    )


async def serve_asset(
    request: Request, settings: ServerSettings, file_path: str
) -> Response:
    refused = reject_disallowed_host(request, settings)
    if refused is not None:
        return refused
    assets = (settings.page_dir / "assets").resolve()
    wanted = (assets / file_path).resolve()
    is_inside_assets = wanted.is_relative_to(assets)
    if not is_inside_assets or not wanted.is_file():
        return PlainTextResponse("Not found.", status_code=404)
    return FileResponse(wanted)


def create_app(settings: ServerSettings, container: AppContainer) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        cleanup_tasks = start_workspace_cleanup(container.workspace)
        try:
            async with container.additional_lifespan():
                yield
        finally:
            await (
                container.sessions.flush_interrupted()
            )  # replies still running keep their finished steps
            for task in cleanup_tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*cleanup_tasks, return_exceptions=True)
            await stop_kernels(container.workspace)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/")
    async def page(request: Request) -> Response:
        return await serve_page(request, settings)

    @app.get("/assets/{file_path:path}")
    async def asset(request: Request, file_path: str) -> Response:
        return await serve_asset(request, settings, file_path)

    @app.websocket("/ws/chat")
    async def chat(
        websocket: WebSocket,
        chat_id: str | None = None,
        project_id: str | None = None,
        open_saved: bool = Query(
            default=False, alias="open"
        ),  # a click on a saved chat, not a dropped-link resume
        notebook: str
        | None = None,  # "page": this chat works on the notebook open in JupyterLab
    ) -> None:
        await serve_chat(
            websocket,
            container.sessions,
            chat_id,
            settings.port,
            settings.extra_origins,
            requested_project_id=project_id,
            open_saved=open_saved,
            page_notebook=notebook == "page",
        )

    return app
