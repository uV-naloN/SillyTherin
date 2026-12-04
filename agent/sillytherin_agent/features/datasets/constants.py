"""Dataset paths visible to the workspace and notebook kernel."""

POOL_DIR = ".dataset-pool"
KERNEL_POOL_ROOT = (
    "/" + POOL_DIR
)  # where kernels see the pool; the relative links land here
VIEWS_DIR = ".dataset-views"

DOWNLOAD_ACTION = (
    "kg_download_dataset"  # the panel action that downloads one picked Kaggle dataset
)
MAX_PENDING_IMPORTS = 8  # picked Kaggle downloads a chat may have waiting at once
RECONNECT = "Connect to Kaggle again to download this dataset."
