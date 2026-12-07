"""Network capture session routes."""

import asyncio
import time
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Response,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import FileResponse
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from app.db import get_db
from app.schemas import (
    NetworkCaptureLogsDelete,
    NetworkCaptureSessionCreate,
    NetworkCaptureSessionRead,
    NetworkCaptureSessionsDelete,
    ScreenshotCaptureInput,
)
from app.services.network_capture import manager

router = APIRouter(
    prefix="/network-capture/sessions", tags=["network-capture"]
)

DbSession = Annotated[AsyncSession, Depends(get_db)]


@router.post(
    "",
    response_model=NetworkCaptureSessionRead,
    status_code=status.HTTP_201_CREATED,
)
async def start_network_capture(
    payload: NetworkCaptureSessionCreate, db: DbSession
) -> NetworkCaptureSessionRead:
    """Open a catalog game or CSV job and record its network traffic.

    Args:
        payload: The catalog game to open.
        db: Active database session.

    Returns:
        The created or reused network capture session.
    """
    session, reused = await manager.start_session(
        db,
        payload.game_id,
        game_name=payload.game_name,
        provider_name=payload.provider_name,
        url=payload.url,
    )
    return NetworkCaptureSessionRead.model_validate(session).model_copy(
        update={"reused": reused}
    )


@router.get("", response_model=list[NetworkCaptureSessionRead])
async def list_network_capture_sessions() -> list[NetworkCaptureSessionRead]:
    """List saved and active network capture sessions, newest first."""
    return [
        NetworkCaptureSessionRead.model_validate(session)
        for session in manager.list_sessions()
    ]


@router.get(
    "/{session_id}",
    response_model=NetworkCaptureSessionRead,
)
async def get_network_capture_session(
    session_id: str,
) -> NetworkCaptureSessionRead:
    """Return the current state of one network capture."""
    return NetworkCaptureSessionRead.model_validate(
        manager.get_session(session_id)
    )


@router.get(
    "/{session_id}/preview",
    responses={200: {"content": {"image/jpeg": {}}}, 204: {}},
)
async def get_network_capture_preview(session_id: str) -> Response:
    """Return the latest in-memory browser preview frame."""
    session = manager.get_preview_session(session_id)
    if session is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    if session.preview_image is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return Response(
        content=session.preview_image,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@router.websocket("/{session_id}/stream")
async def stream_network_capture(
    websocket: WebSocket, session_id: str
) -> None:
    """Stream live preview frames and receive game input over one connection."""
    await websocket.accept()
    try:
        session = manager.get_live_session(session_id)
    except HTTPException as exc:
        await websocket.close(
            code=4404 if exc.status_code == status.HTTP_404_NOT_FOUND else 4409,
            reason=str(exc.detail)[:123],
        )
        return

    receive_task = asyncio.create_task(websocket.receive_json())
    last_frame: bytes | None = None
    last_touch = time.monotonic()
    try:
        while session.status in {"starting", "running"}:
            frame = session.preview_image
            if frame is not None and frame != last_frame:
                await websocket.send_bytes(frame)
                last_frame = frame

            now = time.monotonic()
            if now - last_touch >= 30:
                try:
                    session = manager.get_live_session(session_id)
                except HTTPException as exc:
                    await websocket.send_json(
                        {"type": "error", "error": str(exc.detail)}
                    )
                    await websocket.close(code=4409, reason=str(exc.detail)[:123])
                    return
                last_touch = now

            done, _ = await asyncio.wait({receive_task}, timeout=0.05)
            if not done:
                continue

            try:
                message = receive_task.result()
            except WebSocketDisconnect:
                return
            except ValueError as exc:
                await websocket.send_json(
                    {"type": "error", "error": f"Invalid message: {exc}"}
                )
            else:
                input_id = message.get("id") if isinstance(message, dict) else None
                try:
                    if (
                        not isinstance(message, dict)
                        or message.get("type") != "input"
                    ):
                        raise ValueError("Expected an input message.")
                    payload = ScreenshotCaptureInput.model_validate(
                        message.get("payload")
                    )
                    await manager.send_input(session_id, payload)
                except (ValidationError, ValueError) as exc:
                    await websocket.send_json(
                        {
                            "type": "input_result",
                            "id": input_id,
                            "ok": False,
                            "error": str(exc),
                        }
                    )
                except HTTPException as exc:
                    await websocket.send_json(
                        {
                            "type": "input_result",
                            "id": input_id,
                            "ok": False,
                            "error": str(exc.detail),
                        }
                    )
                else:
                    await websocket.send_json(
                        {"type": "input_result", "id": input_id, "ok": True}
                    )
            receive_task = asyncio.create_task(websocket.receive_json())

        await websocket.send_json({"type": "status", "status": session.status})
        await websocket.close(code=1000)
    except WebSocketDisconnect:
        return
    finally:
        if not receive_task.done():
            receive_task.cancel()
            await asyncio.gather(receive_task, return_exceptions=True)


@router.websocket("/{session_id}/desktop")
async def stream_network_capture_desktop(
    websocket: WebSocket, session_id: str
) -> None:
    """Relay one session's noVNC WebSocket to its localhost-only VNC server."""
    if "binary" not in websocket.scope.get("subprotocols", []):
        await websocket.close(code=4400, reason="The binary WebSocket protocol is required.")
        return
    try:
        session = manager.get_live_session(session_id)
    except HTTPException as exc:
        await websocket.close(
            code=4404 if exc.status_code == status.HTTP_404_NOT_FOUND else 4409,
            reason=str(exc.detail)[:123],
        )
        return
    if session.desktop_port is None:
        await websocket.close(
            code=4409,
            reason="The full browser desktop is unavailable for this session.",
        )
        return

    await websocket.accept(subprotocol="binary")
    try:
        reader, writer = await asyncio.open_connection(
            "127.0.0.1", session.desktop_port
        )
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

    async def keep_session_active() -> None:
        while True:
            await asyncio.sleep(30)
            try:
                manager.get_live_session(session_id)
            except HTTPException:
                return

    tasks = {
        asyncio.create_task(forward_to_vnc()),
        asyncio.create_task(forward_to_browser()),
        asyncio.create_task(keep_session_active()),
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


@router.post(
    "/{session_id}/input",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def send_network_capture_input(
    session_id: str, payload: ScreenshotCaptureInput
) -> None:
    """Forward user input to the live game browser."""
    await manager.send_input(session_id, payload)


@router.get("/{session_id}/archive")
async def download_network_capture_archive(session_id: str) -> FileResponse:
    """Download all parser-compatible logs and the report for one session."""
    filename = manager.archive_filename(session_id)
    path = manager.create_archive(session_id)
    return FileResponse(
        path,
        media_type="application/zip",
        filename=filename,
        background=BackgroundTask(manager.remove_archive, path),
    )


@router.delete(
    "/logs",
    response_model=list[NetworkCaptureSessionRead],
)
async def delete_network_capture_logs(
    payload: NetworkCaptureLogsDelete,
) -> list[NetworkCaptureSessionRead]:
    """Remove logs for selected sessions, stopping any active captures first."""
    sessions = await manager.delete_log_files(payload.session_ids)
    return [
        NetworkCaptureSessionRead.model_validate(session)
        for session in sessions
    ]


@router.delete(
    "/history",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_network_capture_history(
    payload: NetworkCaptureSessionsDelete,
) -> None:
    """Permanently remove selected capture sessions and their metadata."""
    await manager.delete_sessions(payload.session_ids)


@router.delete(
    "/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def stop_network_capture_session(session_id: str) -> None:
    """Stop a live capture and flush its log to the server's data folder."""
    await manager.stop_session(session_id)
