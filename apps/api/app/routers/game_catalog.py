"""Game catalog scraping routes."""

import asyncio

from fastapi import APIRouter, Response, WebSocket, WebSocketDisconnect, status
from pydantic import ValidationError

from app.schemas import (
    GameCatalogScrapeAutoScrollUpdate,
    GameCatalogScrapeCreate,
    GameCatalogScrapeRead,
    GameCatalogScrapeSummary,
    ScreenshotCaptureInput,
)
from app.services.desktop_relay import relay_desktop, websocket_requests_binary
from app.services.game_catalog import manager
from app.services.local_window import (
    capture_window_jpeg,
    content_point,
    send_window_input,
)

_WINDOW_FRAME_SECONDS = 0.15

router = APIRouter(prefix="/game-catalog", tags=["game-catalog"])


@router.post(
    "/scrapes",
    response_model=GameCatalogScrapeRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_game_catalog_scrape(
    payload: GameCatalogScrapeCreate | None = None,
) -> GameCatalogScrapeRead:
    """Start an extraction in its own worker process and browser.

    Up to 50 extractions run in parallel; a 409 is returned beyond that.
    """
    config = payload or GameCatalogScrapeCreate()
    return GameCatalogScrapeRead.model_validate(
        manager.start(
            url=config.url,
            games_container=config.games_container,
            game_item=config.game_item,
            title_selector=config.title_selector,
            auto_scroll=config.auto_scroll,
            load_more=config.load_more,
            load_more_selector=config.load_more_selector,
        )
    )


@router.get("/scrapes", response_model=list[GameCatalogScrapeSummary])
async def list_game_catalog_scrapes() -> list[GameCatalogScrapeSummary]:
    """List active and recent extractions, newest first, without values."""
    return [
        GameCatalogScrapeSummary.model_validate(session)
        for session in manager.list_sessions()
    ]


@router.get(
    "/scrapes/{session_id}",
    response_model=GameCatalogScrapeRead,
)
async def get_game_catalog_scrape(
    session_id: str,
) -> GameCatalogScrapeRead:
    """Return the latest progress or results for one scrape."""
    return GameCatalogScrapeRead.model_validate(manager.get(session_id))


@router.patch(
    "/scrapes/{session_id}",
    response_model=GameCatalogScrapeSummary,
)
async def update_game_catalog_scrape(
    session_id: str, payload: GameCatalogScrapeAutoScrollUpdate
) -> GameCatalogScrapeSummary:
    """Turn automatic scrolling or "Load more" clicks on or off while running.

    With it off, the run keeps collecting values that the operator reveals
    by scrolling the live browser view.
    """
    return GameCatalogScrapeSummary.model_validate(
        manager.set_options(
            session_id,
            auto_scroll=payload.auto_scroll,
            load_more=payload.load_more,
        )
    )


@router.delete(
    "/scrapes/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def stop_game_catalog_scrape(session_id: str) -> Response:
    """Stop one scrape and close its server-side browser."""
    await manager.stop(session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.websocket("/scrapes/{session_id}/desktop")
async def stream_game_catalog_scrape_desktop(
    websocket: WebSocket, session_id: str
) -> None:
    """Mirror a running extraction's full Chrome window to the client.

    Relays the client's noVNC WebSocket to the extraction's localhost-only
    VNC server, the same way network capture streams its browser desktop.
    """
    if not websocket_requests_binary(websocket):
        await websocket.close(
            code=4400, reason="The binary WebSocket protocol is required."
        )
        return
    port = manager.get_live_desktop_port(session_id)
    if port is None:
        await websocket.close(
            code=4409,
            reason="The live browser view is unavailable for this extraction.",
        )
        return

    await relay_desktop(
        websocket,
        port,
        lambda: manager.get_live_desktop_port(session_id) == port,
    )


@router.websocket("/scrapes/{session_id}/window")
async def stream_game_catalog_scrape_window(
    websocket: WebSocket, session_id: str
) -> None:
    """Stream JPEG frames of a running extraction's local Chrome window.

    Used on Windows development machines, where headed Chrome opens on the
    local screen instead of a private Linux desktop. Frames include the
    address bar, tabs, and window buttons.
    """
    hwnd = manager.get_live_window_handle(session_id)
    if hwnd is None:
        await websocket.close(
            code=4409,
            reason="The local browser window is unavailable for this extraction.",
        )
        return
    await websocket.accept()

    def still_live() -> bool:
        return manager.get_live_window_handle(session_id) == hwnd

    async def stream_frames() -> None:
        last_frame: bytes | None = None
        while still_live():
            frame = await asyncio.to_thread(capture_window_jpeg, hwnd)
            if frame is not None and frame != last_frame:
                await websocket.send_bytes(frame)
                last_frame = frame
            await asyncio.sleep(_WINDOW_FRAME_SECONDS)

    async def forward_input() -> None:
        # Same message shape as the network capture preview stream:
        # {"type": "input", "id": n, "payload": ScreenshotCaptureInput}.
        while True:
            message = await websocket.receive_json()
            if not isinstance(message, dict) or message.get("type") != "input":
                continue
            try:
                payload = ScreenshotCaptureInput.model_validate(
                    message.get("payload")
                )
            except ValidationError as exc:
                await websocket.send_json(
                    {
                        "type": "input_result",
                        "id": message.get("id"),
                        "ok": False,
                        "error": exc.errors()[0]["msg"],
                    }
                )
                continue
            ok = False
            if payload.action == "scroll" and payload.x is not None and payload.y is not None:
                # Chrome reroutes posted wheel messages to the window under
                # the real cursor, so scroll the page itself instead.
                point = await asyncio.to_thread(
                    content_point, hwnd, payload.x, payload.y
                )
                if point is not None:
                    ok = manager.scroll_page(
                        session_id,
                        point[0],
                        point[1],
                        payload.delta_x,
                        payload.delta_y,
                    )
            if not ok:
                ok = await asyncio.to_thread(
                    send_window_input,
                    hwnd,
                    payload.action,
                    x=payload.x,
                    y=payload.y,
                    key=payload.key,
                    text=payload.text,
                    delta_x=payload.delta_x,
                    delta_y=payload.delta_y,
                )
            await websocket.send_json(
                {
                    "type": "input_result",
                    "id": message.get("id"),
                    "ok": ok,
                    **({} if ok else {"error": "The browser window ignored it."}),
                }
            )

    tasks = {
        asyncio.create_task(stream_frames()),
        asyncio.create_task(forward_input()),
    }
    try:
        done, pending = await asyncio.wait(
            tasks, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            try:
                task.result()
            except (WebSocketDisconnect, RuntimeError, OSError, ValueError):
                return
        await websocket.close(code=1000)
    except (WebSocketDisconnect, RuntimeError, OSError):
        return
