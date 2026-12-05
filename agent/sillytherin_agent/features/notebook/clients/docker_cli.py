"""Calling the docker command line from async code."""

import asyncio
import socket
import subprocess


def run_docker(*args: str, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, timeout=timeout, check=False
    )


async def docker(*args: str, timeout: float = 60) -> subprocess.CompletedProcess:
    return await asyncio.to_thread(run_docker, *args, timeout=timeout)


def free_ports(n: int) -> list[int]:
    socks = []
    try:
        for _ in range(n):
            s = socket.socket()
            s.bind(("127.0.0.1", 0))
            socks.append(s)
        return [s.getsockname()[1] for s in socks]
    finally:
        for s in socks:
            s.close()
