# @jupyterlab/agent-window-extension

A floating, draggable agent window for JupyterLab. It talks to a running SillyTherin agent server (`python -m core` in ResearchAgent) over its `/ws/chat` WebSocket. The look comes from the `--st-*` variables of the SillyTherin themes and falls back to the stock JupyterLab variables.
