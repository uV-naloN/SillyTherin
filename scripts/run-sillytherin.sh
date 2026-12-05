#!/usr/bin/env bash
# Start the agent backend and JupyterLab together; Ctrl+C stops both.
set -euo pipefail
# Usage: run-sillytherin.sh [folder-to-open]   (default: current directory)
WORK_DIR="$(cd "${1:-.}" && pwd)"
cd "$(dirname "$(readlink -f "$0")")/.."

LAB_PORT="${LAB_PORT:-8899}"

(
  cd agent
  exec .venv/bin/python -m sillytherin_agent \
    --workspace-dir "${WORK_DIR}" \
    --allow-origin "http://127.0.0.1:${LAB_PORT}" \
    --allow-origin "http://localhost:${LAB_PORT}"
) &
agent_pid=$!

trap 'kill "$agent_pid" 2>/dev/null || true' EXIT INT TERM

echo "SillyTherin: http://127.0.0.1:${LAB_PORT}/lab"
.venv/bin/jupyter lab --dev-mode --no-browser --ip=127.0.0.1 \
  --port="${LAB_PORT}" --notebook-dir="${WORK_DIR}" \
  --IdentityProvider.token= --ServerApp.password=
