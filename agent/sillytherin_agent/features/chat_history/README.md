# chat_history

Saved chats: every chat with a first message is stored under its workspace and listed in the side list. A short title is written by the model from the first message.

| File                         | Holds                                                   |
| ---------------------------- | ------------------------------------------------------- |
| `models.py`                  | the saved-chat tables and runtime data                  |
| `rules.py`                   | pure rules for titles and saved history                 |
| `service.py`                 | saving a conversation and coordinating title generation |
| `repository.py`              | SQLite storage (`SavedChats`)                           |
| `clients.py`                 | the model-backed title writer                           |
| `schemas.py`, `constants.py` | frames to the browser; limits                           |

**Deleting:** the customer deletes a chat after a confirmation, and it is gone for good. `repository.delete_chat` removes the chat only when it belongs to the named workspace (its messages go with it), and `ChatSessions.discard_chat` then stops a running reply and drops the chat from memory. The tab that shows it is told with `chat.deleted`.

**Uses:** projects. **Tests:** `tests/features/chat_history/`.
