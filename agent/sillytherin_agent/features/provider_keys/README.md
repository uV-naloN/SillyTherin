# provider_keys

The keys of the services SillyTherin can use: OpenRouter, OpenAI, Groq, Exa and SerpApi. Saved in the workspace database, shown to the page only as dots plus the last four characters. Only OpenRouter's key is used by the app so far; the others are stored for later stories.

| File            | Holds                                                     |
| --------------- | --------------------------------------------------------- |
| `constants.py`  | the five provider ids, key limits, texts, action names    |
| `models.py`     | the `provider_keys` table and the row the page sees       |
| `schemas.py`    | browser payloads and answers                              |
| `exceptions.py` | `KeyProblem`; the replies for a missing or failing key    |
| `rules.py`      | what a key must look like; the mask                       |
| `repository.py` | the SQL                                                   |
| `service.py`    | list, save, remove, `key_for`, the one-time `.env` import |

**Uses:** nothing. **Used by:** `chat` and `chat_history` (the OpenRouter key per message). **Tests:** `tests/features/provider_keys/`.
