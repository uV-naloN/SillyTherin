"""Reading which modules and variables a notebook defines."""

import ast
import json
import re

from sillytherin_agent.features.notebook.models import (
    NotebookBindings,
)

MAX_BINDINGS = 64


MAX_BINDING_CHARS = 128


PUBLIC_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*\Z")


MODULE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*\Z")


EXCLUDED_BINDINGS = {"In", "Out", "exit", "quit", "get_ipython"}


MISSING_GLOBAL = re.compile(r"name '([A-Za-z_][A-Za-z0-9_]*)' is not defined")


BINDINGS_EXPR = (
    "(lambda names: __import__('json').dumps({"
    "'modules': {k: globals()[k].__dict__.get('__name__', '') for k in names[:65] "
    "if len(k) <= 128 and type(globals()[k]) is __import__('types').ModuleType},"
    "'variables': [k for k in names[:65] "
    "if len(k) <= 128 and type(globals()[k]) is not __import__('types').ModuleType],"
    "'truncated': len(names) > 64 or any(len(k) > 128 for k in names[:65])"
    "}))(sorted(k for k in globals() if k.isidentifier() and not k.startswith('_') "
    "and k not in ('In','Out','exit','quit','get_ipython')))"
)


def missing_global_name(error_name: str | None, error_value: object) -> str | None:
    if error_name != "NameError" or not isinstance(error_value, str):
        return None
    match = MISSING_GLOBAL.fullmatch(error_value)
    return match.group(1) if match else None


def decode_notebook_bindings(value: dict) -> NotebookBindings | None:
    """Accept only bounded, display-safe metadata from a correlated kernel reply."""
    try:
        if value.get("status") != "ok":
            return None
        payload = json.loads(ast.literal_eval(value["data"]["text/plain"]))
        modules = payload["modules"]
        variables = payload["variables"]
        truncated = payload.get("truncated", False)
        if not isinstance(modules, dict) or not isinstance(variables, list):
            return None
        if type(truncated) is not bool:
            return None
        if len(modules) + len(variables) > 4096:
            return None
        if not all(
            isinstance(alias, str)
            and isinstance(module, str)
            and len(alias) <= MAX_BINDING_CHARS
            and len(module) <= MAX_BINDING_CHARS
            and PUBLIC_NAME.fullmatch(alias)
            and MODULE_NAME.fullmatch(module)
            and alias not in EXCLUDED_BINDINGS
            for alias, module in modules.items()
        ):
            return None
        if not all(
            isinstance(name, str)
            and len(name) <= MAX_BINDING_CHARS
            and PUBLIC_NAME.fullmatch(name)
            and name not in EXCLUDED_BINDINGS
            for name in variables
        ):
            return None
        names = sorted(set(modules) | set(variables))[:MAX_BINDINGS]
        return NotebookBindings(
            {name: modules[name] for name in names if name in modules},
            [name for name in names if name in variables and name not in modules],
            truncated or len(set(modules) | set(variables)) > MAX_BINDINGS,
        )
    except (KeyError, ValueError, TypeError, SyntaxError, AttributeError):
        return None
