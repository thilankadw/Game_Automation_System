"""Network capture session routes."""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from fastapi.responses import FileResponse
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
