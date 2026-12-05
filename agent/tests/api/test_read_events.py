"""read_events: the chat socket's read loop."""

import asyncio
from types import SimpleNamespace

from starlette.websockets import WebSocketDisconnected

from sillytherin_agent.api.connection import read_events
from sillytherin_agent.api.sessions import ChatOutbox


class DisconnectedSocket:
    """A socket the app already gave up on, e.g. after a send to a closed tab failed."""

    async def receive_text(self) -> str:
        raise WebSocketDisconnected(
            'WebSocket is not connected. Need to call "accept" first.'
        )


def test_stops_without_reading_once_the_outbox_let_go_of_the_socket():
    socket = DisconnectedSocket()
    outbox = ChatOutbox()
    outbox.attach(socket)
    outbox.detach(socket)

    asyncio.run(read_events(socket, SimpleNamespace(outbox=outbox)))
