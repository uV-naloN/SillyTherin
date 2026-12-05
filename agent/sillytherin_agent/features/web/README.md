# web

The two internet tools the model can use, and the choice of search provider.

| File                         | Holds                                                                                                                                         |
| ---------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| `constants.py`, `schemas.py` | providers, vendor addresses, browser payloads, the hit shape (`SearchHit`)                                                                    |
| `exceptions.py`              | `SearchProblem`, missing-key note, failure messages                                                                                           |
| `service.py`                 | the provider check, the choice (kept in `app_settings`), and one search with the chosen provider (DuckDuckGo fallback only for a missing key) |
| `clients/`                   | `duckduckgo.py`, `exa.py`, `serpapi.py`                                                                                                       |
| `tools/web_search.py`        | `web_search`: asks the search service                                                                                                         |
| `tools/protocols.py`         | what the tool needs from the app (`SearchAccess`)                                                                                             |
| `tools/read_page.py`         | `read_page`: open a public page and return its text                                                                                           |

**Uses:** provider_keys, app_settings. **Tests:** `tests/features/web/`.
