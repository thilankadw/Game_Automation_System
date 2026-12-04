"""FastAPI application and shared routes."""

import asyncio
import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import SCREENSHOT_DIR
from app.db import engine, get_db
from app.routers import (
    capture_config,
    game_catalog,
    game_providers,
    games,
    network_capture,
    network_capture_catalog,
    ocr,
    roi_capture,
    roi_sets,
    screenshot_capture,
)
from app.services.browser import headless
from app.services.game_catalog import manager as game_catalog_manager
from app.services.network_capture import manager as network_capture_manager
from app.services.ocr_extraction import manager as ocr_manager
from app.services.roi_capture import manager as roi_capture_manager
from app.services.screenshot_capture import manager as screenshot_manager
from app.services.virtual_display import (
    ensure_virtual_display,
    stop_virtual_display,
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Release the browser sessions and database engine on shutdown."""
    # Start Xvfb before any Playwright launch so screenshot capture, ROI
    # capture, and the live preview all get headed Chrome on a Linux server.
    display_ready = await asyncio.to_thread(ensure_virtual_display)
    if sys.platform.startswith("linux") and not display_ready:
        if headless():
            logger.warning(
                "No X display is available, so Chrome will run headless. Many "
                "provider games block headless browsers or render a blank "
                "canvas. Install Xvfb with 'sudo apt install xvfb' and restart "
                "the API to use a virtual display."
            )
        else:
            logger.error(
                "BROWSER_HEADLESS is disabled but no X display is available. "
                "Install Xvfb with 'sudo apt install xvfb' or set DISPLAY, "
                "otherwise Chrome cannot launch."
            )

    if sys.platform == "win32" and not isinstance(
        asyncio.get_running_loop(), asyncio.ProactorEventLoop
    ):
        # uvicorn's --reload factory picks a SelectorEventLoop on Windows,
        # which cannot spawn the Playwright driver used for browser capture.
        logger.warning(
            "ROI and screenshot capture need a Proactor event loop on "
            "Windows. Restart uvicorn with --loop none."
        )
    yield
    await roi_capture_manager.shutdown()
    await screenshot_manager.shutdown()
    await game_catalog_manager.shutdown()
    await network_capture_manager.shutdown()
    await ocr_manager.shutdown()
    stop_virtual_display()
    await engine.dispose()


app = FastAPI(title="Game Automation System API", lifespan=lifespan)

DbSession = Annotated[AsyncSession, Depends(get_db)]

app.include_router(capture_config.router)
app.include_router(game_catalog.router)
app.include_router(game_providers.router)
app.include_router(games.router)
app.include_router(network_capture.router)
app.include_router(network_capture_catalog.router)
app.include_router(roi_sets.router)
app.include_router(roi_capture.router)
app.include_router(screenshot_capture.router)
app.include_router(screenshot_capture.game_router)
app.include_router(ocr.router)
app.mount(
    "/screenshots",
    StaticFiles(directory=SCREENSHOT_DIR),
    name="screenshots",
)


@app.get("/health")
async def health(db: DbSession) -> dict[str, str]:
    """Check that the API and database are reachable."""
    await db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "ok"}
