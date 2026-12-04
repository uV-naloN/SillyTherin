# notebook

The project notebook: editing cells, running them in a per-project Docker kernel, and showing the model what the notebook holds.

| Folder or file            | Holds                                                                                  |
| ------------------------- | -------------------------------------------------------------------------------------- |
| `models.py`, `schemas.py` | run results, bindings, panel props and frames                                          |
| `rules.py`                | pure rules for editing cells, reviewing code, retrying failed calculations             |
| `service/`                | `NotebookService` (`notebook_service`), `outputs`, `model_context`, `recovery`, `runs` |
| `repository.py`           | reading and editing the notebook files in project folders                              |
| `clients/`                | `kernels` (container per project), `docker_cli`, `output_cap`, `bindings`              |
| `tools/`                  | `notebook_read`, `notebook_edit`, `notebook_run`, and the write rules as middleware    |

**Uses:** datasets, projects. **Tests:** `tests/features/notebook/`.
