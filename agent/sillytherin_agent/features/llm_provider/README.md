# llm_provider

Which model providers the app can talk to, the one merged Model list, and the pick each workspace remembers. A provider is a table in `config.toml` (`[providers.<id>]`: a label, a kind and an address); its key comes from `provider_keys`. A provider shows in the list only when its key is saved and its list loads.

| File            | Holds                                                                 |
| --------------- | --------------------------------------------------------------------- |
| `constants.py`  | provider ids, list limits, texts                                      |
| `models.py`     | a provider's group of models, a list note, the pick                   |
| `rules.py`      | how a model id names its provider; the switch and unavailable texts   |
| `repository.py` | the picks file in the config folder (owner-only, replaced atomically) |
| `service.py`    | the merged list, `connection_for`, the remembered pick                |

**Uses:** `provider_keys`. **Used by:** `chat`, and `bootstrap.py` hands a connection lookup to `chat_history`. **Tests:** `tests/features/llm_provider/`.
