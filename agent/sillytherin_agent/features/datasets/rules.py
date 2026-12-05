"""Pure decisions about datasets: which ones need a description, and the code that loads one.

Describing: a ready row that has no catalog description, no assistant description and no
known column names needs a description ("write"). Every file in the project may
be read without asking the user, whoever added it.

Loading: the Python is the same as the panel's "Copy load code", kept equal to
frontend/src/panel/lib/loadCode.ts by tests (tests/features/datasets/test_load_code.py): a pandas
reader per file extension, at most five tables, a folder listing when there
is no table file. Paths are written as quoted string literals, so a file name
can never become code. No I/O.
"""

import json
from typing import TYPE_CHECKING

from sillytherin_agent.features.datasets.schemas import DescribeNeed

if TYPE_CHECKING:
    from sillytherin_agent.features.datasets.schemas import DatasetRecordView

DESCRIPTION_MAX = 300  # one line, like catalog descriptions
ELLIPSIS = "…"


def describe_need(view: "DatasetRecordView") -> DescribeNeed | None:
    """ "write" for a ready row that says nothing about itself; None when it already does or isn't ready.

    Where the data came from (a pasted link, an upload, a cell) does not matter: any project file may be read.
    """
    if (
        view["status"] != "ready"
        or view.get("description")
        or view.get("assistant_description")
    ):
        return None
    if (
        view["origin"] == "created" and view.get("columns") != []
    ):  # names known, or not read yet
        return None
    return "write"


def one_line(text: object, limit: int) -> str:
    """Printable characters only, whitespace runs as one space, at most `limit` chars ("…" when cut).

    Names and descriptions go into what the model reads, so stored text must never add lines to it.
    """
    printable = "".join(c if c.isprintable() else " " for c in str(text))
    line = " ".join(printable.split())
    if len(line) <= limit:
        return line
    return line[: limit - 1].rstrip() + ELLIPSIS


def one_line_description(text: str) -> str:
    """A description as one line of at most DESCRIPTION_MAX chars."""
    return one_line(text, DESCRIPTION_MAX)


LOOK_FIRST_NAMES_SHOWN = (
    5  # enough to recognise the data; the full list is in dataset_list
)


def look_first_message(names: list[str]) -> str:
    """Tells the model to look at the project's undescribed data before it fetches new data."""
    shown = ", ".join(names[:LOOK_FIRST_NAMES_SHOWN])
    return (
        f"The project already has data that says nothing about itself: {shown}. Look at its first rows with "
        "notebook_run (its load_code is in dataset_list) before downloading anything: it may be what the user "
        "wants. If it isn't, download after that."
    )


TABLES_MAX = 5  # same as loadCode.ts
# (file name suffixes, reader call with {path} for the quoted path) — same order as READERS in loadCode.ts
READERS: list[tuple[tuple[str, ...], str]] = [
    ((".csv", ".csv.gz"), "pd.read_csv({path})"),
    ((".tsv", ".tsv.gz"), 'pd.read_csv({path}, sep="\\t")'),
    ((".parquet",), "pd.read_parquet({path})"),
    ((".jsonl",), "pd.read_json({path}, lines=True)"),
    ((".json",), "pd.read_json({path})"),
    ((".xlsx", ".xls"), "pd.read_excel({path})"),
    ((".feather",), "pd.read_feather({path})"),
]


def load_code(view: "DatasetRecordView") -> str:
    """Load code for one dataset_list row: created files by their /work path, downloads by their files."""
    if view["origin"] == "created":
        return _created_load_code(view["path"])
    tables = [
        (path, template)
        for path in view["files"]
        if (template := _reader(path)) is not None
    ]
    if not tables:
        return f"import os\n\nfolder = {_quoted(view['path'])}\nprint(sorted(os.listdir(folder)))\n"
    lines = ["import pandas as pd", ""]
    for i, (path, template) in enumerate(tables[:TABLES_MAX]):
        lines.append(
            f"{'df' if i == 0 else f'df{i + 1}'} = {template.format(path=_quoted(path))}"
        )
    if len(tables) > TABLES_MAX:
        lines.append(f"# {len(tables) - TABLES_MAX} more data files in {view['path']}/")
    lines.append("df.head()")
    return "\n".join(lines) + "\n"


def _created_load_code(path: str) -> str:
    template = _reader(path)
    if template is None:
        return f"print(open({_quoted(path)}).read(2000))\n"
    return (
        "\n".join(
            [
                "import pandas as pd",
                "",
                f"df = {template.format(path=_quoted(path))}",
                "df.head()",
            ]
        )
        + "\n"
    )


def _reader(path: str) -> str | None:
    lowered = path.lower()
    return next(
        (template for suffixes, template in READERS if lowered.endswith(suffixes)), None
    )


def _quoted(path: str) -> str:
    """A Python string literal for the path (json.dumps, like JSON.stringify in the panel): a name can't become code."""
    return json.dumps(path)
