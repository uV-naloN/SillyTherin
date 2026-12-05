"""The remembered pick of each workspace: one owner-only JSON file in the app's config folder."""

import json
import os
import re
from pathlib import Path

from sillytherin_agent.features.llm_provider.constants import (
    PICKS_FILE_VERSION,
    PROJECT_ID_PATTERN,
)
from sillytherin_agent.features.llm_provider.models import ModelSelection

OWNER_ONLY_MODE = 0o600
MAX_MODEL_CHARS = 200
MAX_EFFORT_CHARS = 64


class PickFile:
    """Reads and writes the picks file; no network. Same atomic owner-only write as the Kaggle sign-in file."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> dict[str, ModelSelection]:
        """Workspace id -> pick. Empty when the file is missing, unreadable or of another version; bad entries are skipped."""
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if (
            not isinstance(saved, dict)
            or saved.get("version") != PICKS_FILE_VERSION
            or not isinstance(saved.get("workspaces"), dict)
        ):
            return {}
        picks = {
            project_id: pick_from(entry)
            for project_id, entry in saved["workspaces"].items()
        }
        return {
            project_id: pick
            for project_id, pick in picks.items()
            if pick and re.fullmatch(PROJECT_ID_PATTERN, project_id)
        }

    def save(self, project_id: str, picks: ModelSelection) -> None:
        """Store one workspace's pick, keeping the others; written to a temp file, set to owner-only, then moved into place."""
        workspaces = {**self.load(), project_id: picks}
        content = {
            "version": PICKS_FILE_VERSION,
            "workspaces": {
                key: {"model": pick.model, "effort": pick.effort}
                for key, pick in workspaces.items()
            },
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.path.with_name(f".{self.path.name}.tmp")
        descriptor = os.open(
            temp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, OWNER_ONLY_MODE
        )
        with os.fdopen(descriptor, "w", encoding="utf-8") as temp_file:
            json.dump(content, temp_file)
        os.chmod(
            temp_path, OWNER_ONLY_MODE
        )  # an older temp file may have had other bits
        os.replace(temp_path, self.path)


def pick_from(entry: object) -> ModelSelection | None:
    """One saved pick, or None when a value is missing, not text, or over its limit."""
    if not isinstance(entry, dict):
        return None
    model, effort = entry.get("model"), entry.get("effort")
    if not (isinstance(model, str) and isinstance(effort, str)):
        return None
    if not (0 < len(model) <= MAX_MODEL_CHARS and 0 < len(effort) <= MAX_EFFORT_CHARS):
        return None
    return ModelSelection(model=model, effort=effort)
