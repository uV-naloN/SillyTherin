"""Packages import each other in one direction, and the feature folders keep their fixed file names."""

import ast
from collections.abc import Iterator
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CORE_ROOT = REPO_ROOT / "sillytherin_agent"
FEATURES_ROOT = CORE_ROOT / "features"

# Two-way imports allowed between packages; the reorganization removed the last ones, so this stays empty
KNOWN_TWO_WAY_PAIRS: set[frozenset[str]] = set()

ROLE_NAMES = {
    "schemas",
    "models",
    "service",
    "rules",
    "exceptions",
    "repository",
    "clients",
    "tools",
    "constants",
}
FEATURE_FOLDER_EXTRAS = {"__init__.py", "README.md", "__pycache__"}
PUBLIC_ROLES = {"service", "rules", "exceptions", "models", "schemas", "constants"}
FEATURE_DEPENDS_ON = {
    "chat": {
        "notebook",
        "datasets",
        "kaggle",
        "chat_history",
        "projects",
        "provider_keys",
        "web",
        "llm_provider",
    },
    "notebook": {"datasets", "projects"},
    "datasets": {"kaggle", "projects"},
    "chat_history": {"projects", "provider_keys"},
    "kaggle": {"projects"},
    "projects": set(),
    "provider_keys": set(),
    "llm_provider": {"provider_keys"},
    "app_settings": set(),
    "web": {"provider_keys", "app_settings"},
    "workspace": {"projects"},
}
# Lower number = higher layer; a module may import only its own layer or lower ones
LAYER_OF_PACKAGE = {
    "__main__": 0,
    "bootstrap": 0,
    "api": 1,
    "features": 2,
    "agent": 3,
    "db": 4,
    "shared": 4,
    "config": 4,
}
TABLE_REGISTRATION_MODULE = "sillytherin_agent.db.schema"


def module_name(path: Path) -> str:
    parts = path.relative_to(REPO_ROOT).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def is_type_checking_block(node: ast.stmt) -> bool:
    return isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test)


def module_level_imports(body: list[ast.stmt]) -> Iterator[str]:
    """Core modules imported when the module loads; imports inside functions and TYPE_CHECKING blocks don't count."""
    for node in body:
        if is_type_checking_block(node):
            continue
        if (
            isinstance(node, ast.ImportFrom)
            and node.module
            and node.module.startswith("sillytherin_agent")
        ):
            yield from (f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            yield from (
                alias.name
                for alias in node.names
                if alias.name.startswith("sillytherin_agent")
            )
        elif isinstance(node, ast.If | ast.Try):
            yield from module_level_imports(node.body + node.orelse)


def core_modules() -> dict[str, Path]:
    return {
        module_name(path): path
        for path in CORE_ROOT.rglob("*.py")
        if "migrations" not in path.parts
    }


def resolve(imported: str, known_modules: dict[str, Path]) -> str | None:
    parts = imported.split(".")
    for length in range(len(parts), 0, -1):
        candidate = ".".join(parts[:length])
        if candidate in known_modules:
            return candidate
    return None


def import_edges() -> Iterator[tuple[str, str]]:
    modules = core_modules()
    for importer, path in modules.items():
        for imported in module_level_imports(ast.parse(path.read_text()).body):
            target = resolve(imported, modules)
            if not target or target == importer:
                continue
            if not is_table_registration(importer, target):
                yield importer, target


def package_of(module: str) -> str:
    parts = module.split(".")
    if len(parts) > 2 and parts[1] in ("domains", "features"):
        return f"{parts[1]}.{parts[2]}"
    return parts[1] if len(parts) > 1 else "sillytherin_agent"


def two_way_package_pairs() -> set[frozenset[str]]:
    package_edges = {
        (package_of(a), package_of(b))
        for a, b in import_edges()
        if package_of(a) != package_of(b)
    }
    return {
        frozenset(edge) for edge in package_edges if (edge[1], edge[0]) in package_edges
    }


def feature_and_role(module: str) -> tuple[str, str] | None:
    parts = module.split(".")
    if len(parts) < 3 or parts[1] != "features":
        return None
    return parts[2], (parts[3] if len(parts) > 3 else "")


def is_table_registration(importer: str, target: str) -> bool:
    feature_role = feature_and_role(target)
    return (
        importer == TABLE_REGISTRATION_MODULE
        and feature_role is not None
        and feature_role[1] == "models"
    )


def layer(module: str) -> int | None:
    parts = module.split(".")
    return LAYER_OF_PACKAGE.get(parts[1]) if len(parts) > 1 else 0


def test_no_new_two_way_imports_between_packages() -> None:
    new_pairs = two_way_package_pairs() - KNOWN_TWO_WAY_PAIRS
    assert new_pairs == set(), (
        f"packages import each other: {sorted(map(sorted, new_pairs))}"
    )


def test_removed_two_way_imports_leave_the_known_list() -> None:
    gone = KNOWN_TWO_WAY_PAIRS - two_way_package_pairs()
    assert gone == set(), (
        f"no longer two-way, delete from KNOWN_TWO_WAY_PAIRS: {sorted(map(sorted, gone))}"
    )


def test_layers_import_only_their_own_layer_or_lower() -> None:
    upward = [
        f"{importer} -> {target}"
        for importer, target in import_edges()
        if None not in (layer(importer), layer(target))
        and layer(target) < layer(importer)
    ]
    assert upward == []


def test_features_import_each_other_along_the_arrows_only() -> None:
    wrong = []
    for importer, target in import_edges():
        source, imported = feature_and_role(importer), feature_and_role(target)
        if source is None or imported is None or source[0] == imported[0]:
            continue
        allowed_feature = imported[0] in FEATURE_DEPENDS_ON.get(source[0], set())
        if not (allowed_feature and imported[1] in PUBLIC_ROLES):
            wrong.append(f"{importer} -> {target}")
    assert wrong == []


def test_api_imports_only_public_feature_roles() -> None:
    wrong = []
    for importer, target in import_edges():
        imported = feature_and_role(target)
        if (
            importer.split(".")[1:2] == ["api"]
            and imported is not None
            and imported[1] not in PUBLIC_ROLES
        ):
            wrong.append(f"{importer} -> {target}")
    assert wrong == []


def test_feature_folders_use_only_the_fixed_file_names() -> None:
    folders = (
        [
            path
            for path in FEATURES_ROOT.iterdir()
            if path.is_dir() and path.name != "__pycache__"
        ]
        if FEATURES_ROOT.is_dir()
        else []
    )
    unknown = [
        str(entry.relative_to(REPO_ROOT))
        for folder in folders
        for entry in folder.iterdir()
        if entry.name not in FEATURE_FOLDER_EXTRAS and entry.stem not in ROLE_NAMES
    ]
    assert unknown == []
