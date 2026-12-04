"""Provider ids, the limits on a provider's model list, and the texts shown to the page."""

OPENROUTER_ID = "openrouter"
OPENAI_ID = "openai"
OPENROUTER_LABEL = "OpenRouter"

WIRE_SEPARATOR = ":"  # a model of a provider other than OpenRouter is sent as "<provider id>:<model id>"
PROJECT_ID_PATTERN = r"^[a-z0-9][a-z0-9-]{0,39}$"  # a workspace key in the picks file outside this is ignored

PICKS_FILE_VERSION = 1

NO_MODEL_REPLY = "Choose a model in the chat box first."
UNAVAILABLE_NOTE = (
    "{provider} models unavailable. Check the key in Settings → Providers."
)
SWITCH_NOTICE = "Switched to {model} ({provider})"
