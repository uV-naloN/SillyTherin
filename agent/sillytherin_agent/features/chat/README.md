# chat

One chat turn: the user's message goes in, the model's streamed answer and tool steps come out.

| File                      | Holds                                                               |
| ------------------------- | ------------------------------------------------------------------- |
| `schemas.py`              | the user message, model selection and picker payloads               |
| `rules.py`                | the Model and Effort pickers, Settings switches and request options |
| `service/turn.py`         | `run_turn` and `TurnServices` (what a turn needs from the app)      |
| `service/session_init.py` | what a new chat starts with, and the pickers it shows for its model |

**Entry points:** `service.turn.run_turn`, called from `sillytherin_agent/api/handlers/chat.py`. The tool list and the objects a turn receives are built in `sillytherin_agent/bootstrap.py`.
**Uses:** notebook, datasets, kaggle, chat_history, projects, web (services only) and the LLM engine in `sillytherin_agent/agent/`.
**Tests:** `tests/features/chat/`, and `tests/api/test_chat_socket.py` for the WebSocket flow.
