"""Relay a browser noVNC WebSocket to a localhost-only VNC server.

Network capture and web extraction both run headed Chrome on a private Xvfb
desktop (see :mod:`app.services.network_capture_desktop`). x11vnc listens on
``127.0.0.1`` only, so the API bridges the client's WebSocket to it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from fastapi import WebSocket, WebSocketDisconnect

_LIVENESS_INTERVAL_SECONDS = 30


def websocket_requests_binary(websocket: WebSocket) -> bool:
    """Return whether the client asked for noVNC's ``binary`` subprotocol."""
    return "binary" in websocket.scope.get("subprotocols", [])


async def relay_desktop(
    websocket: WebSocket,
    port: int,
    is_alive: Callable[[], bool],
) -> None:
    """Accept the WebSocket and pipe bytes to and from a local VNC port.

    Args:
        websocket: The client's noVNC WebSocket, not yet accepted.
        port: Localhost TCP port the VNC server listens on.
        is_alive: Checked periodically; the relay ends once it returns
            ``False`` so a finished session does not keep the socket open.
    """
    await websocket.accept(subprotocol="binary")
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
    except OSError:
        await websocket.close(
            code=1011,
            reason="Could not connect to the private browser desktop.",
        )
        return

    async def forward_to_vnc() -> None:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            payload = message.get("bytes")
            if payload is None and message.get("text") is not None:
                payload = message["text"].encode("utf-8")
            if payload:
                writer.write(payload)
                await writer.drain()

    async def forward_to_browser() -> None:
        while data := await reader.read(65_536):
            await websocket.send_bytes(data)

    async def watch_session() -> None:
        while True:
            await asyncio.sleep(_LIVENESS_INTERVAL_SECONDS)
            if not is_alive():
                return

    tasks = {
        asyncio.create_task(forward_to_vnc()),
        asyncio.create_task(forward_to_browser()),
        asyncio.create_task(watch_session()),
    }
    try:
        done, pending = await asyncio.wait(
            tasks, return_when=asyncio.FIRST_COMPLETED
        )
        for task in done:
            try:
                task.result()
            except (OSError, WebSocketDisconnect):
                pass
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass
        try:
            await websocket.close(code=1000)
        except (RuntimeError, WebSocketDisconnect):
            pass
