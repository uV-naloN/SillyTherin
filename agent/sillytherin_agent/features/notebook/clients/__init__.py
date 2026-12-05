"""Running notebook cells in per-project Docker containers.

One file per topic: `kernels` (the registry), `docker_cli`, `output_cap`, `bindings`.
"""

from sillytherin_agent.features.notebook.clients.kernels import KernelRegistry

__all__ = ["KernelRegistry"]
