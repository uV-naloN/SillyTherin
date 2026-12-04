"""Pure rules for editing cells, reviewing code, and retrying failed calculations."""

import ast
import re
from typing import Literal

import nbformat
from nbformat import NotebookNode

from sillytherin_agent.features.notebook.schemas import CellType
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError

SHELL = "runs a shell command"
DELETES = "deletes files"
MOVES = "moves files"
WRITES_OUTSIDE = "writes outside the project folder"
INSTALLS = "installs packages"
HIDDEN_CODE = "runs hidden code"
LOW_LEVEL = "low-level system access"
SENDS_DATA = "sends data out"
UNPARSEABLE = "couldn't check this code"

# Full names of risky calls, after resolving import aliases
CALLS = {
    "os.system": SHELL,
    "os.popen": SHELL,
    "os.posix_spawn": SHELL,
    "os.posix_spawnp": SHELL,
    "os.remove": DELETES,
    "os.unlink": DELETES,
    "os.rmdir": DELETES,
    "os.removedirs": DELETES,
    "shutil.rmtree": DELETES,
    "os.rename": MOVES,
    "os.renames": MOVES,
    "os.replace": MOVES,
    "shutil.move": MOVES,
    "eval": HIDDEN_CODE,
    "exec": HIDDEN_CODE,
    "compile": HIDDEN_CODE,
    "__import__": HIDDEN_CODE,
    "os.fork": LOW_LEVEL,
    "os.forkpty": LOW_LEVEL,
    "requests.post": SENDS_DATA,
    "requests.put": SENDS_DATA,
    "requests.patch": SENDS_DATA,
    "httpx.post": SENDS_DATA,
    "httpx.put": SENDS_DATA,
    "httpx.patch": SENDS_DATA,
}
CALL_PREFIXES = {
    "os.exec": SHELL,
    "os.spawn": SHELL,
    "subprocess.": SHELL,
    "importlib.": HIDDEN_CODE,
}
# Importing these is already risky
MODULES = {
    "subprocess": SHELL,
    "pty": SHELL,
    "ctypes": LOW_LEVEL,
    "importlib": HIDDEN_CODE,
    "smtplib": SENDS_DATA,
    "ftplib": SENDS_DATA,
}
# Methods that are risky on any object
DELETE_METHODS = {"unlink", "rmdir"}
# Methods risky only on a pathlib Path, because str.replace and DataFrame.rename are everyday code
PATH_MOVE_METHODS = {"rename", "replace"}
PATH_WRITE_METHODS = {"write_text", "write_bytes", "touch", "mkdir"}
SEND_METHODS = {"post", "put", "patch"}  # on a requests/httpx/aiohttp session
SEND_MODULES = {"requests", "httpx", "aiohttp"}
SOCKET_METHODS = {"bind", "listen"}

SHELL_CELL_MAGICS = ("%%bash", "%%sh", "%%cmd", "%%script", "%%system", "%%powershell")
SHELL_LINE_MAGICS = ("%system", "%sx", "%sc")
INSTALL_MAGICS = ("%pip", "%conda", "%mamba")
HIDDEN_MAGICS = ("%run", "%load", "%%writefile")
SHELL_ASSIGN_RE = re.compile(r"^[\w\s,\[\]()]+=\s*!")
DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _outside(path: str) -> bool:
    """An absolute path, a drive path, or one that climbs out with `..`."""
    parts = re.split(r"[\\/]", path)
    return path.startswith(("/", "\\")) or bool(DRIVE_RE.match(path)) or ".." in parts


def _magics(code: str, reasons: list[str]) -> str:
    """Note IPython ! and % lines, and replace them with `pass` so ast can read the rest."""
    lines = code.splitlines()
    first = lines[0].strip() if lines else ""
    if first.startswith(SHELL_CELL_MAGICS):
        reasons.append(SHELL)
        return ""
    if first.startswith(HIDDEN_MAGICS):
        reasons.append(HIDDEN_CODE)
    out = []
    for line in lines:
        stripped = line.lstrip()
        indent = line[: len(line) - len(stripped)]
        word = stripped.split(maxsplit=1)[0] if stripped else ""
        if stripped.startswith("!") or SHELL_ASSIGN_RE.match(stripped):
            reasons.append(SHELL)
            if re.search(r"!\s*(pip|conda|mamba|apt|apt-get)\b", stripped):
                reasons.append(INSTALLS)
        elif word in INSTALL_MAGICS:
            reasons.append(INSTALLS)
        elif word in SHELL_LINE_MAGICS:
            reasons.append(SHELL)
        elif word in HIDDEN_MAGICS:
            reasons.append(HIDDEN_CODE)
        elif not stripped.startswith("%"):
            out.append(line)
            continue
        out.append(indent + "pass")
    return "\n".join(out)


class _Checker(ast.NodeVisitor):
    def __init__(self):
        self.reasons: list[str] = []
        self.aliases: dict[str, str] = {}  # local name -> full dotted name
        self.modules: set[str] = set()

    def flag(self, reason: str) -> None:
        self.reasons.append(reason)

    # ---- imports ----

    def _imported(self, module: str) -> None:
        top = module.split(".")[0]
        self.modules.add(top)
        if top in MODULES:
            self.flag(MODULES[top])

    def visit_Import(self, node: ast.Import) -> None:
        for a in node.names:
            self._imported(a.name)
            self.aliases[a.asname or a.name.split(".")[0]] = (
                a.name if a.asname else a.name.split(".")[0]
            )
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        self._imported(module)
        for a in node.names:
            self.aliases[a.asname or a.name] = f"{module}.{a.name}"
        self.generic_visit(node)

    # ---- calls ----

    def full_name(self, node: ast.AST) -> str | None:
        """Dotted name of a call target with aliases resolved: sp.run -> subprocess.run."""
        if isinstance(node, ast.Name):
            return self.aliases.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            base = self.full_name(node.value)
            return f"{base}.{node.attr}" if base else None
        return None

    def is_path(self, node: ast.AST) -> bool:
        """`Path(...)`, `pathlib.Path(...)` or a name made from one."""
        if isinstance(node, ast.Call):
            name = self.full_name(node.func) or ""
            return name.split(".")[-1] in (
                "Path",
                "PurePath",
                "PosixPath",
                "WindowsPath",
            )
        return False

    def visit_Call(self, node: ast.Call) -> None:
        name = self.full_name(node.func)
        if name:
            if name in CALLS:
                self.flag(CALLS[name])
            for prefix, reason in CALL_PREFIXES.items():
                if name.startswith(prefix):
                    self.flag(reason)
            if (
                name == "getattr"
                and len(node.args) > 1
                and not isinstance(node.args[1], ast.Constant)
            ):
                self.flag(HIDDEN_CODE)
            if name == "open":
                self._check_open(node)
        if isinstance(node.func, ast.Attribute):
            method, target = node.func.attr, node.func.value
            if method in DELETE_METHODS:
                self.flag(DELETES)
            if method in PATH_MOVE_METHODS and self.is_path(target):
                self.flag(MOVES)
            if (
                method in PATH_WRITE_METHODS
                and self.is_path(target)
                and self._literal_outside(target.args[:1])
            ):
                self.flag(WRITES_OUTSIDE)
            if method in SEND_METHODS and self.modules & SEND_MODULES:
                self.flag(SENDS_DATA)
            if method in SOCKET_METHODS and "socket" in self.modules:
                self.flag(LOW_LEVEL)
            if method.startswith(("to_", "save")) and self._literal_outside(
                node.args[:1]
            ):
                self.flag(
                    WRITES_OUTSIDE
                )  # df.to_csv("/etc/x"), plt.savefig("../x.png")
        self.generic_visit(node)

    @staticmethod
    def _literal_outside(args: list[ast.AST]) -> bool:
        return (
            bool(args)
            and isinstance(args[0], ast.Constant)
            and isinstance(args[0].value, str)
            and _outside(args[0].value)
        )

    def _check_open(self, node: ast.Call) -> None:
        mode = (
            node.args[1]
            if len(node.args) > 1
            else next((k.value for k in node.keywords if k.arg == "mode"), None)
        )
        writing = (
            isinstance(mode, ast.Constant)
            and isinstance(mode.value, str)
            and any(c in mode.value for c in "wax+")
        )
        if writing and self._literal_outside(node.args[:1]):
            self.flag(WRITES_OUTSIDE)


def check(code: str) -> list[str]:
    """Reasons the code is risky, without duplicates; empty list = safe to auto-run."""
    reasons: list[str] = []
    python = _magics(code, reasons)
    try:
        tree = ast.parse(python)
    except SyntaxError:
        reasons.append(UNPARSEABLE)
    else:
        checker = _Checker()
        checker.visit(tree)
        reasons += checker.reasons
    return list(dict.fromkeys(reasons))


REPEATABLE_FUNCTIONS = frozenset(
    {
        "abs",
        "all",
        "any",
        "bool",
        "dict",
        "enumerate",
        "float",
        "int",
        "len",
        "list",
        "max",
        "min",
        "print",
        "range",
        "round",
        "set",
        "sorted",
        "str",
        "sum",
        "tuple",
        "zip",
    }
)
REPEATABLE_METHODS = frozenset(
    {
        "astype",
        "copy",
        "corr",
        "count",
        "describe",
        "dropna",
        "head",
        "hist",
        "info",
        "isna",
        "max",
        "mean",
        "median",
        "min",
        "plot",
        "read_csv",
        "read_json",
        "read_parquet",
        "shape",
        "sort_values",
        "std",
        "sum",
        "tail",
        "value_counts",
    }
)
REPEATABLE_NODES = frozenset(
    {
        ast.Module,
        ast.Expr,
        ast.Assign,
        ast.AnnAssign,
        ast.Name,
        ast.Load,
        ast.Store,
        ast.Constant,
        ast.BinOp,
        ast.UnaryOp,
        ast.BoolOp,
        ast.Compare,
        ast.IfExp,
        ast.List,
        ast.Tuple,
        ast.Set,
        ast.Dict,
        ast.Subscript,
        ast.Slice,
        ast.Attribute,
        ast.Call,
        ast.keyword,
    }
)
UNSAFE_RETRY_KEYWORDS = frozenset(
    {
        "backend",
        "converters",
        "default",
        "file",
        "inplace",
        "key",
        "out",
        "storage_options",
    }
)


def is_repeatable_call(call: ast.Call) -> bool:
    if any(
        keyword.arg is None or keyword.arg in UNSAFE_RETRY_KEYWORDS
        for keyword in call.keywords
    ):
        return False
    if isinstance(call.func, ast.Name):
        return call.func.id in REPEATABLE_FUNCTIONS
    if isinstance(call.func, ast.Attribute):
        return call.func.attr in REPEATABLE_METHODS
    return False


def is_repeatable_node(node: ast.AST) -> bool:
    is_operator = isinstance(node, (ast.operator, ast.unaryop, ast.boolop, ast.cmpop))
    return type(node) in REPEATABLE_NODES or is_operator


def is_repeatable_source(source: str) -> bool:
    try:
        tree = ast.parse(source)
    except (SyntaxError, RecursionError):
        return False
    for node in ast.walk(tree):
        if not is_repeatable_node(node):
            return False
        if isinstance(node, ast.Call) and not is_repeatable_call(node):
            return False
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            return False
        if isinstance(node, (ast.Attribute, ast.Subscript)) and isinstance(
            node.ctx, ast.Store
        ):
            return False
    return True


def require_repeatable_correction(
    previous_source: str, replacement_source: str
) -> None:
    if not all(
        is_repeatable_source(source) for source in (previous_source, replacement_source)
    ):
        raise WorkspaceError(
            ErrorCode.BAD_PAYLOAD,
            "This step may have persistent or unknown effects. Ask the user to review and run it in the notebook; "
            "it was not edited or rerun.",
        )


MAX_SOURCE_BYTES = 100 * 1024
Direction = Literal["up", "down"]
CELL_TYPES = ("code", "markdown")
DIRECTIONS = ("up", "down")


def get_version(nb: NotebookNode) -> int:
    """metadata.sillytherin.version (0 for a new notebook)."""
    return int(nb.metadata.get("sillytherin", {}).get("version", 0))


def bump_version(nb: NotebookNode) -> int:
    """Add 1 to the version and return it."""
    meta = nb.metadata.setdefault("sillytherin", {})
    meta["version"] = get_version(nb) + 1
    return meta["version"]


def mark_assistant_cell(cell: NotebookNode) -> None:
    cell.metadata.setdefault("sillytherin", {})["created_by"] = "assistant"


def record_kernel_generation(cell: NotebookNode, generation: str) -> None:
    cell.metadata.setdefault("sillytherin", {})["kernel_generation"] = generation


def cell_kernel_generation(cell: NotebookNode) -> str | None:
    return cell.metadata.get("sillytherin", {}).get("kernel_generation")


def clear_kernel_generation(cell: NotebookNode) -> None:
    cell.metadata.get("sillytherin", {}).pop("kernel_generation", None)


# ---- cells -------------------------------------------------------------------------


def find_cell(nb: NotebookNode, cell_id: str) -> NotebookNode:
    """The cell with this id; NOT_FOUND otherwise."""
    for cell in nb.cells:
        if cell.get("id") == cell_id:
            return cell
    raise WorkspaceError(ErrorCode.NOT_FOUND, "That cell no longer exists.")


def _index(nb: NotebookNode, cell_id: str) -> int:
    return nb.cells.index(find_cell(nb, cell_id))


def add_cell(
    nb: NotebookNode, cell_type: CellType, after_id: str | None
) -> NotebookNode:
    """Insert an empty cell after `after_id`, or at the end; return it."""
    if cell_type not in CELL_TYPES:
        raise WorkspaceError(ErrorCode.BAD_TYPE, "Cells are code or notes.")
    position = len(nb.cells) if after_id is None else _index(nb, after_id) + 1
    cell = (
        nbformat.v4.new_code_cell("")
        if cell_type == "code"
        else nbformat.v4.new_markdown_cell("")
    )
    nb.cells.insert(position, cell)
    return cell


def update_cell(nb: NotebookNode, cell_id: str, source: str) -> None:
    """Replace a cell's source."""
    cell = find_cell(nb, cell_id)
    if len(source.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise WorkspaceError(ErrorCode.TOO_LARGE, "A cell can hold at most 100 KB.")
    if cell.source != source:
        clear_kernel_generation(cell)
    cell.source = source


def delete_cell(nb: NotebookNode, cell_id: str) -> None:
    nb.cells.pop(_index(nb, cell_id))


def move_cell(nb: NotebookNode, cell_id: str, direction: Direction) -> None:
    """Move one place up or down; moving past either end does nothing."""
    if direction not in DIRECTIONS:
        raise WorkspaceError(ErrorCode.BAD_PAYLOAD, "Cells move up or down.")
    i = _index(nb, cell_id)
    j = i - 1 if direction == "up" else i + 1
    if 0 <= j < len(nb.cells):
        nb.cells[i], nb.cells[j] = nb.cells[j], nb.cells[i]


def reorder_cell(nb: NotebookNode, cell_id: str, before_id: str | None = None) -> None:
    """Move a cell to just before `before_id`, or to the end when it is None."""
    i = _index(nb, cell_id)
    if before_id == cell_id:
        return
    j = len(nb.cells) if before_id is None else _index(nb, before_id)
    cell = nb.cells.pop(i)
    if j > i:
        j -= 1
    nb.cells.insert(j, cell)


def duplicate_cell(nb: NotebookNode, cell_id: str) -> NotebookNode:
    """Copy a cell's type and source right below it; outputs start empty."""
    cell = find_cell(nb, cell_id)
    if cell.cell_type == "code":
        new = nbformat.v4.new_code_cell(cell.source)
    else:
        new = nbformat.v4.new_markdown_cell(cell.source)
    nb.cells.insert(_index(nb, cell_id) + 1, new)
    return new


def clear_cell_outputs(nb: NotebookNode, cell_id: str) -> None:
    """Clear one code cell's outputs and run number; keep its source."""
    cell = find_cell(nb, cell_id)
    if cell.cell_type != "code":
        raise WorkspaceError(ErrorCode.NOT_CODE, "Notes don't have outputs.")
    cell.outputs = []
    cell.execution_count = None
    clear_kernel_generation(cell)
    cell.metadata.get("sillytherin", {}).pop("status", None)


def clear_outputs(nb: NotebookNode) -> None:
    """Clear outputs and run numbers of all code cells; keep sources."""
    for cell in nb.cells:
        if cell.cell_type == "code":
            cell.outputs = []
            cell.execution_count = None
            clear_kernel_generation(cell)
            cell.metadata.get("sillytherin", {}).pop("status", None)
