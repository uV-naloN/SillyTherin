"""The providers that can hold a key, the key limits, and the texts shown to the page."""

PROVIDER_IDS: tuple[str, ...] = (
    "openrouter",
    "openai",
    "groq",
    "exa",
    "serpapi",
)  # the row order on the page
KEY_MIN_CHARS = 8
KEY_MAX_CHARS = 512
MASK_DOTS = "••••"
ENV_PLACEHOLDER = "your-key-here"  # the value in .env.example; never counts as a key

EMPTY_KEY_MESSAGE = "Paste a key first"
BAD_KEY_MESSAGE = "That key isn't valid."
WRITE_FAILED_MESSAGE = "Couldn't save the key. Try again."
NO_KEY_REPLY = "Add your OpenRouter key in Settings → Providers to get replies."
NO_PROVIDER_KEY_REPLY = (
    "Add your {provider} key in Settings → Providers to get replies."
)
KEY_REJECTED_REPLY = "{provider} didn't accept the key. Check the key in Settings → Providers, then send your message again."
QUOTA_USED_UP_REPLY = "{provider} says the limit is used up. Check your plan or billing there, then send your message again."
PROVIDER_UNREACHABLE_REPLY = (
    "{provider} can't be reached right now. Try again in a moment."
)

LIST_ACTION = "pk_list"
SAVE_ACTION = "pk_save"
REMOVE_ACTION = "pk_remove"
