"""Disk space and how sizes are shown."""

import shutil
from pathlib import Path


def disk_free(path: Path) -> int:
    return shutil.disk_usage(path).free


def human_size(n: int) -> str:
    """143.8 MB style (decimal units, like the catalogs)."""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:,.0f} {unit}" if unit == "B" else f"{n:,.1f} {unit}"
        n /= 1000
    return f"{n:,.1f} TB"
