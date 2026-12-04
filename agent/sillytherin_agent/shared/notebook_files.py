"""Atomic writes for project notebook files."""

import os
from pathlib import Path

import nbformat
from nbformat import NotebookNode


def write_notebook(path: Path, notebook: NotebookNode) -> None:
    """Write notebook.ipynb atomically: a temp file, then os.replace."""
    nbformat.validate(notebook)
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as temporary_file:
            nbformat.write(notebook, temporary_file)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
