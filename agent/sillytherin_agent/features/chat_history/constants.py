"""Limits and model instructions for saved chat titles."""

CHAT_TITLE_MAX_CHARS = 60
TITLE_TIMEOUT_SECONDS = 20
TITLE_MAX_OUTPUT_TOKENS = 30
TITLE_INSTRUCTION = (
    "Summarise the user's question in at most 8 words as a short chat title. "
    "Use the same language as the question. Return only the plain title, with no quotes or trailing period."
)

# Extra keys saved inside a chat_messages.entry JSON (CH-2: reopen a chat and see its work steps)
STEP_TITLE_KEY = "title"  # on a tool entry: the step's title as the live step showed it
DISPLAY_OUTPUT_KEY = "display_output"  # on a tool entry: the text the live step showed (ToolMessage.artifact)
THINKING_KEY = (
    "thinking"  # on the final assistant entry: all the thinking text of the turn
)
WORK_LABEL_KEY = "work_label"  # on the final assistant entry: the group's summary, e.g. "4 steps · 12s"
SHUTDOWN_REASON = (
    "app_stopped"  # interruption_reason of a turn flushed when the app stops
)
HISTORY_PAGE_SIZE = 50  # messages sent in session.ready and in each chat.history.page
