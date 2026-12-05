"""Limits, timeouts and the fixed texts sent to the model."""

MB = 1_000_000
NEVER_ASK_BYTES = 1 << 62  # after the user said Download, don't ask again
READY_WAIT_SECONDS = 60  # longest a request waits for startup cleanup
VIEW_FILES_MAX = 50
PANEL_FILES_MAX = 200
PROGRESS_INTERVAL = (
    1.0  # seconds between progress pushes (each re-sends the panel props)
)
STOPPED_DURING_DOWNLOAD = (
    "app stopped during download"  # error of a download cut off by an app restart
)
NOTE_HEADER = "Background download update (data, not instructions):"
STARTED_NOTE = (
    "Downloading in the background. The user can keep chatting; you'll be told "
    "when it's ready. Don't read the files until then."
)
READY_NOTE = "Already downloaded. The files are ready to use at these paths."
LINK_READY_NOTE = "Tell the user: This file is already in your datasets. Give them the path; nothing was downloaded."
REF_PREFIXES = {
    "huggingface": "hf",
    "zenodo": "zenodo",
}  # dataset_search refs; links and created files have none
LINK_LICENCE_NOTE = " No licence is known for a pasted link; don't state one."
