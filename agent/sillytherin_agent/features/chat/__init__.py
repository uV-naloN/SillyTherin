"""What the app's business code needs from the chat screen, kept apart from any one chat UI.

Tools, settings, pickers and progress talk to the small Protocols in `ports`; the web
server provides them for each open chat (sillytherin_agent/server/ws_adapters.py).
"""
