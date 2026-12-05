# app_settings

App-wide choices that are not a key, kept as `name` → `value` rows in one table. Global: shared by every workspace and chat. Today it holds one row, `search_provider` (written by `web`); the LLM provider choice (PC-3) can reuse it.

| File            | Holds                                             |
| --------------- | ------------------------------------------------- |
| `constants.py`  | name and value limits, the save-failed text       |
| `models.py`     | the `app_settings` table                          |
| `repository.py` | the SQL: `get(name)`, `put(name, value)`          |
| `rules.py`      | `SettingsWriteFailed`                             |
| `service.py`    | `AppSettings`: `get` and `put` for other features |

**Uses:** nothing. **Used by:** `web`. **Tests:** `tests/features/app_settings/`.
