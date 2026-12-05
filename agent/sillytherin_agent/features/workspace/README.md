# workspace

The folder the user works in, as the assistant sees it: the folder JupyterLab is opened on (`--workspace-dir`), or the project's own `files/` folder without it. Read-only: nothing here writes to disk.

| Folder or file              | Holds                                                                                    |
| --------------------------- | ---------------------------------------------------------------------------------------- |
| `models.py`, `constants.py` | the root, one listed entry, one listing; caps and labels                                 |
| `rules.py`                  | pure rules: which paths stay inside, name filter, text sniff, file type, the JSON and line |
| `service.py`                | `WorkspaceFiles`: finds the root and lists one folder; the only file-system access       |
| `tools/`                    | the `workspace_list` LLM tool                                                            |

**Uses:** projects. **Tests:** `tests/features/workspace/`.
