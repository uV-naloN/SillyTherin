"""Labels, caps and fixed notes for workspace listings."""

LAB_ROOT_LABEL = "."  # the root when the agent was started on JupyterLab's folder
PROJECT_ROOT_LABEL = "/work"  # the root when it lists the project's own files
SPECIAL_FILES_NOTE = (
    "Entries of kind other are special system files, not documents. Do not open or use them. "
    "Tell the user they are there and ask what they want before doing anything with them."
)
TEXT_SNIFF_BYTES = 4096  # bytes read from a file to decide whether it is text
LIST_MAX_ENTRIES = 500  # entries shown per listing; the rest are counted
ITEMS_COUNT_MAX = 1000  # entries counted inside each listed folder
PATH_MAX_CHARS = 1024
PATTERN_MAX_CHARS = 200
