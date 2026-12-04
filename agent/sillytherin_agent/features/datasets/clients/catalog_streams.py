"""Downloading one catalog file with time limits, size and checksum checks."""

import asyncio
import errno
import hashlib
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import httpx

from sillytherin_agent.features.datasets.clients.catalogs import (
    CHUNK_SIZE,
    open_checked,
)
from sillytherin_agent.features.datasets.models import PlannedFile
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError


def download_failed(reason: str) -> WorkspaceError:
    return WorkspaceError(ErrorCode.DOWNLOAD_FAILED, reason)


async def open_within(
    client: httpx.AsyncClient, url: str, seconds: float, **options
) -> httpx.Response:
    """open_checked with a time limit, in the calling task.

    asyncio.wait_for would run the request in a task of its own (Python 3.11), and
    httpcore's connection must be opened, read and closed in one task.
    """
    async with asyncio.timeout(seconds):
        return await open_checked(client, url, **options)


async def next_chunk_within(chunks: AsyncIterator[bytes], seconds: float) -> bytes:
    """The next body chunk, or TimeoutError after `seconds`; read in the calling task (see open_within)."""
    async with asyncio.timeout(seconds):
        return await anext(chunks)


async def stream_file(
    file: PlannedFile,
    dest: Path,
    *,
    client: httpx.AsyncClient,
    on_bytes: Callable[[int], Awaitable[None]],
    stall_timeout: float,
) -> None:
    """Download one file to `dest`, following redirects by hand (each hop checked).

    Aborts past the declared size, on a stall, or on a write error; verifies
    size and checksum. Raises WorkspaceError(DOWNLOAD_FAILED, reason).
    `on_bytes` may raise to stop the download (disk full, cancel).
    """
    algo, _, expected = (file.checksum or "").partition(":")
    hasher = hashlib.new(algo) if algo in ("md5", "sha256") else None
    try:
        response = await open_within(client, file.url, stall_timeout, catalog_only=True)
    except TimeoutError as e:
        raise download_failed(f"stalled on {file.path}") from e
    except httpx.HTTPError as e:
        raise download_failed(f"network error on {file.path}") from e
    chunks = response.aiter_bytes(CHUNK_SIZE)
    try:
        if response.status_code != 200:
            raise download_failed(f"HTTP {response.status_code} on {file.path}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        received = 0
        with open(dest, "wb") as out:  # noqa: ASYNC230 - small sequential chunk writes; a thread hop per chunk costs more
            while True:
                try:
                    chunk = await next_chunk_within(chunks, stall_timeout)
                except StopAsyncIteration:
                    break
                received += len(chunk)
                if received > file.size:
                    raise download_failed(
                        f"{file.path} is bigger than the catalog said"
                    )
                if hasher:
                    hasher.update(chunk)
                try:
                    out.write(chunk)
                except OSError as e:
                    if e.errno == errno.ENOSPC:
                        raise download_failed("disk full") from e
                    raise download_failed(f"couldn't write {file.path}") from e
                await on_bytes(len(chunk))
    except TimeoutError as e:
        raise download_failed(f"stalled on {file.path}") from e
    except httpx.HTTPError as e:
        raise download_failed(f"network error on {file.path}") from e
    finally:
        await chunks.aclose()
        await response.aclose()
    if received != file.size:
        raise download_failed(f"{file.path} is incomplete")
    if hasher and hasher.hexdigest() != expected:
        raise download_failed(f"checksum mismatch on {file.path}")
