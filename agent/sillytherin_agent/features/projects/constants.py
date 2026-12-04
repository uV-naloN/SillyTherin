"""Project paths and identifiers."""

import re

PROJECT_ID_MAX = 40
PROJECT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
PROJECT_NAME_MAX = 80
DEFAULT_PROJECT_ID = "default"
DEFAULT_PROJECT_NAME = "Default"
FALLBACK_ID = "project"
NOTEBOOK_FILE = "notebook.ipynb"
FILES_DIR = "files"
PROJECT_KEY = "project_id"
PROJECT_GENERATION_KEY = "project_generation"
