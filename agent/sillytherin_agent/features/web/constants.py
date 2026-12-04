"""The web search providers, their vendor addresses, and the texts shown to the model and the page."""

SEARCH_PROVIDER_IDS: tuple[str, ...] = (
    "duckduckgo",
    "exa",
    "serpapi",
)  # the menu order
DEFAULT_SEARCH_PROVIDER = "duckduckgo"
SEARCH_PROVIDER_LABELS = {
    "duckduckgo": "DuckDuckGo",
    "exa": "Exa",
    "serpapi": "SerpApi",
}
KEYED_SEARCH_PROVIDERS = ("exa", "serpapi")  # the providers that need a saved key
SETTING_NAME = "search_provider"  # the app_settings row that holds the choice

EXA_URL = "https://api.exa.ai/search"
SERPAPI_URL = "https://serpapi.com/search"
SNIPPET_MAX_CHARS = 300

LOAD_ACTION = "ws_get"
SET_ACTION = "ws_set"
