"""Keep the domain models and transport schemas independent of application logic."""

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CORE_ROOT = REPO_ROOT / "sillytherin_agent"
PACKAGE_ROOTS = (CORE_ROOT, REPO_ROOT / "sillytherin_observability")
OWN_PACKAGE_NAMES = tuple(root.name for root in PACKAGE_ROOTS)
API_DATA_FILES = tuple(CORE_ROOT / "api" / name for name in ("session_frames.py",))
CONVERTER_PREFIXES = ("to_", "from_")
CHECK_DECORATORS = {
    "field_validator",
    "model_validator",
    "model_serializer",
    "field_serializer",
}
CORE_MODEL_MODULES = (CORE_ROOT / "agent" / "models.py",)


FEATURE_DATA_FILE_NAMES = ("models.py", "schemas.py")


def find_feature_data_files() -> list[Path]:
    """Data files of the feature folders, in their single-file or package form."""
    features_root = CORE_ROOT / "features"
    return sorted(
        file
        for name in FEATURE_DATA_FILE_NAMES
        for file in [
            *features_root.glob(f"*/{name}"),
            *features_root.glob(f"*/{name.removesuffix('.py')}/*.py"),
        ]
    )


def find_dto_files() -> list[Path]:
    observability_models = sorted(
        (REPO_ROOT / "sillytherin_observability" / "dtos").glob("*.py")
    )
    return [
        *CORE_MODEL_MODULES,
        *find_feature_data_files(),
        *observability_models,
        *API_DATA_FILES,
    ]


def read_tree(file: Path) -> ast.Module:
    return ast.parse(file.read_text())


def module_name_of(file: Path) -> str:
    relative = file.relative_to(REPO_ROOT).with_suffix("")
    return ".".join(relative.parts)


def imported_modules(tree: ast.Module) -> Iterator[str]:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            yield from (f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)


MODEL_MODULES = tuple(module_name_of(file) for file in find_dto_files()) + (
    "sillytherin_agent.config",
    "sillytherin_agent.db.base",
    "sillytherin_agent.features.chat_history.constants",
    "sillytherin_agent.features.app_settings.constants",
    "sillytherin_agent.features.provider_keys.constants",
    "sillytherin_agent.features.web.constants",
    "sillytherin_agent.features.projects.constants",
    "sillytherin_agent.shared.wire",
    "sillytherin_agent.shared.ui",
)


def is_allowed_import(module: str) -> bool:
    if not module.startswith(OWN_PACKAGE_NAMES):
        return True
    return any(
        module == allowed or module.startswith(f"{allowed}.")
        for allowed in MODEL_MODULES
    )


def decorator_name(decorator: ast.expr) -> str:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    return (
        target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
    )


def is_allowed_method(method: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    is_converter = method.name.startswith(CONVERTER_PREFIXES)
    is_check = any(
        decorator_name(decorator) in CHECK_DECORATORS
        for decorator in method.decorator_list
    )
    return is_converter or is_check


def find_methods(
    tree: ast.Module,
) -> Iterator[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]]:
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            for member in node.body:
                if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef):
                    yield node.name, member


def test_domain_models_and_server_schemas_are_canonical() -> None:
    assert all(file.is_file() for file in (*CORE_MODEL_MODULES, *API_DATA_FILES))
    assert not list(CORE_ROOT.rglob("dtos/*.py"))


@pytest.mark.parametrize("file", find_dto_files(), ids=module_name_of)
def test_dto_module_defines_no_functions(file: Path) -> None:
    functions = [
        node.name
        for node in read_tree(file).body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    ]
    assert functions == [], (
        f"{module_name_of(file)} holds logic: move {functions} to the module that uses them"
    )


@pytest.mark.parametrize("file", find_dto_files(), ids=module_name_of)
def test_dto_class_has_only_converters_and_checks(file: Path) -> None:
    logic = [
        f"{cls}.{method.name}"
        for cls, method in find_methods(read_tree(file))
        if not is_allowed_method(method)
    ]
    assert logic == [], f"{module_name_of(file)} holds logic: {logic}"


@pytest.mark.parametrize("file", find_dto_files(), ids=module_name_of)
def test_dto_module_imports_only_other_dto_modules(file: Path) -> None:
    forbidden = sorted(
        {
            module
            for module in imported_modules(read_tree(file))
            if not is_allowed_import(module)
        }
    )
    assert forbidden == [], f"{module_name_of(file)} imports logic: {forbidden}"
