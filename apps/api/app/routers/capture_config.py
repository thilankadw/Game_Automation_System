"""Capture configuration route."""

from fastapi import APIRouter

from app.schemas import CaptureConfigRead
from app.services.browser import headless, viewport_size

router = APIRouter(prefix="/capture-config", tags=["capture"])


@router.get("", response_model=CaptureConfigRead)
async def get_capture_config() -> CaptureConfigRead:
    """Return the viewport and browser mode used by the capture tools.

    The frontend renders the live preview at this exact size so ROI coordinates
    drawn in the operator's browser match the frames captured by Playwright on
    the server. ``headless`` tells the UI whether the server has a display; when
    it is true, providers may block the game or render a blank canvas.

    Returns:
        The configured capture viewport and headless flag.
    """
    width, height = viewport_size()
    return CaptureConfigRead(
        width=width,
        height=height,
        headless=headless(),
    )
