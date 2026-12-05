"""Background dataset downloads for projects.

Quick checks run inside the tool call (ref, catalog, pool, disk, Download/Skip). Data already in
the shared pool is linked at once; the rest is fetched later on one app-wide queue with
`parallel_downloads` slots. A job fills one pool entry and serves every project waiting for those
files; each waiting project keeps its own dataset id and chat. When a job ends it pushes panel
updates, messages each waiting chat if it's still open, and leaves a one-time note for that chat's
next model turn.

`DatasetService` (in `dataset_service`) is the one entry point. It builds a shared `DatasetState` (rows, queue, pool
helpers) and one object per topic over it: `reading`, `requests`, `kaggle`, `deletion`,
`transfers`. Topics reach each other only through the state, a `schedule` callable, or (the
Kaggle import beside plain requests) one direct reference.
"""

from sillytherin_agent.features.datasets.service.downloads.callbacks import (
    Approve,
    Send,
)
from sillytherin_agent.features.datasets.service.downloads.constants import REF_PREFIXES
from sillytherin_agent.features.datasets.service.downloads.dataset_service import (
    DatasetService,
)
from sillytherin_agent.features.datasets.service.downloads.sizes import human_size

__all__ = ["REF_PREFIXES", "Approve", "DatasetService", "Send", "human_size"]
