# datasets

Data a project works on: downloaded from Hugging Face, Zenodo, Kaggle or a pasted link into a shared pool, or created by the project's own code. Downloads run in the background on one app-wide queue.

| Folder or file              | Holds                                                                                                                                                                                                                              |
| --------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `models.py`, `constants.py` | plans, records, the dataset tables                                                                                                                                                                                                 |
| `schemas.py`                | what the panel and the `dataset_*` tools get back: panel cards, download answers, record views                                                                                                                                     |
| `rules.py`                  | which datasets need a description, and the code that loads one                                                                                                                                                                     |
| `service/downloads/`        | `DatasetService` (in `dataset_service.py`) builds a shared `state` and one object per topic over it: `requests`, `kaggle_import`, `reading`, `deletion`, `transfers`; plus `jobs`, `chat_notes`, `callbacks`, `constants`, `sizes` |
| `service/created_files.py`  | datasets the project's code wrote; `created_scan.py` finds the files, `created_columns.py` reads their column names                                                                                                                |
| `repository/`               | the shared pool, project dataset rows and links, per-project kernel views                                                                                                                                                          |
| `clients/`                  | catalogs (`catalogs.py`, with `catalog_refs.py` and `catalog_streams.py`), pasted links (`links.py`), Kaggle downloads (`kaggle.py`)                                                                                               |
| `tools/`                    | the `dataset_*` LLM tools                                                                                                                                                                                                          |

**Uses:** kaggle, projects. **Tests:** `tests/features/datasets/`.
