# projects

Workspaces: each project is a folder on disk plus a row in the database, and chat sessions are bound to one.

| File            | Holds                                                    |
| --------------- | -------------------------------------------------------- |
| `models.py`     | project records and the `projects` table                 |
| `service.py`    | create, list and look up projects; bind a session to one |
| `repository.py` | reading, creating and locating workspace folders         |
| `constants.py`  | limits and names                                         |

**Uses:** nothing (the lowest feature). **Tests:** `tests/features/projects/`.
