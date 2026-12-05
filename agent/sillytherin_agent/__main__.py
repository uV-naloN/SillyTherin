"""How the app starts; run it with `python -m sillytherin_agent`."""

import argparse
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import FastAPI

    from sillytherin_agent.api.app import ServerSettings

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000


def loopback_origin(value: str) -> str:
    """One origin of a page on this PC, e.g. `http://127.0.0.1:8888`; anything else is refused at start."""
    from sillytherin_agent.api.guard import is_loopback_origin

    if not is_loopback_origin(value):
        raise argparse.ArgumentTypeError(
            f"{value!r} is not a page on this PC: use http://127.0.0.1:PORT, http://localhost:PORT or http://[::1]:PORT"
        )
    return value


def existing_folder(value: str) -> Path:
    """The folder named, resolved once; a missing path or a file is refused at start."""
    folder = Path(value).expanduser().resolve()
    if not folder.is_dir():
        raise argparse.ArgumentTypeError(f"{value!r} is not an existing folder")
    return folder


def read_arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m sillytherin_agent", description="Start SillyTherin on this PC."
    )
    parser.add_argument(
        "--host", default=DEFAULT_HOST, help="only this PC's own addresses are allowed"
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--dev",
        action="store_true",
        help="also accept the live-reload page from `npm run dev` (port 5173)",
    )
    parser.add_argument(
        "--allow-origin",
        action="append",
        default=[],
        metavar="ORIGIN",
        type=loopback_origin,
        help="also accept this page's socket, e.g. http://127.0.0.1:8888 for JupyterLab; this PC's own addresses only, repeatable",
    )
    parser.add_argument(
        "--workspace-dir",
        type=existing_folder,
        default=None,
        metavar="FOLDER",
        help="the folder JupyterLab is opened on; the assistant may list what is inside it",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="print debug lines for chats: reply running while another chat is open, list activity",
    )
    return parser.parse_args(argv)


DEV_MODE_WARNING = (
    "Dev mode: the app also accepts the live-reload page from `npm run dev` on port 5173. "
    "Start without --dev for normal use."
)


def warn_about_dev_mode() -> None:
    print(DEV_MODE_WARNING, file=sys.stderr)


def server_settings(arguments: argparse.Namespace, page_dir: Path) -> "ServerSettings":
    """What the server needs from the start arguments; --dev adds the Vite page's origins, --allow-origin adds the ones named."""
    from sillytherin_agent.api.app import ServerSettings
    from sillytherin_agent.api.guard import DEV_PAGE_ORIGINS

    extra_origins = (DEV_PAGE_ORIGINS if arguments.dev else frozenset()) | frozenset(
        arguments.allow_origin
    )
    return ServerSettings(
        port=arguments.port,
        page_dir=page_dir,
        extra_origins=extra_origins,
        workspace_dir=arguments.workspace_dir,
    )


def create_runtime_app(settings: "ServerSettings") -> "FastAPI":
    from sillytherin_agent.api.app import create_app
    from sillytherin_agent.bootstrap import build_app_container

    return create_app(settings, build_app_container(os.environ, settings.workspace_dir))


def main(argv: list[str] | None = None) -> None:
    arguments = read_arguments(argv)
    # Imported here: config and the database must be checked before anything else loads them
    from sillytherin_agent import config
    from sillytherin_agent.config import ROOT, check_local_host, check_setup

    if arguments.debug:
        import logging

        logging.basicConfig(format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
        logging.getLogger("sillytherin_agent.api").setLevel(logging.DEBUG)
    check_setup()  # wrong Python: say how to fix it before anything else fails
    # Notebook cells run code, so never serve beyond this PC
    check_local_host(arguments.host)
    if arguments.dev:
        warn_about_dev_mode()
    if arguments.allow_origin:
        print(
            f"Also accepting pages from: {', '.join(arguments.allow_origin)}. Start without --allow-origin for normal use.",
            file=sys.stderr,
        )
    from sillytherin_agent.db.engine import database_for

    database_for(
        config.settings().workspaces_dir
    )  # create or upgrade the database now; a damaged or newer file stops here with steps

    import uvicorn

    from sillytherin_agent.api.frames import MAX_FRAME_BYTES

    settings = server_settings(arguments, ROOT / "frontend" / "dist")
    app = create_runtime_app(settings)
    uvicorn.run(
        app,
        host=arguments.host,
        port=arguments.port,
        ws="wsproto",
        ws_max_size=MAX_FRAME_BYTES,
    )


if __name__ == "__main__":
    main()
