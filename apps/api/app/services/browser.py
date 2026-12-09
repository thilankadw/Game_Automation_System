"""Playwright browser configuration shared by the capture services."""

from __future__ import annotations

import ctypes
import os
import sys

VIEWPORT_RATIO = 0.75
FALLBACK_VIEWPORT = (1024, 768)
_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off"}
# ``--disable-blink-features=AutomationControlled`` keeps casino providers from
# serving their anti-bot page to Playwright. Pair it with
# ``ignore_default_args=["--enable-automation"]`` at launch time.
# ``--enable-unsafe-swiftshader`` keeps WebGL games rendering when Chrome falls
# back to software rendering, which is common on headless or GPU-less servers.
_NO_SANDBOX = os.getenv("BROWSER_NO_SANDBOX", "").strip().lower() in _TRUE_VALUES
_LAUNCH_ARGS = [
    "--disable-dev-shm-usage",
    "--no-first-run",
    "--disable-blink-features=AutomationControlled",
    "--enable-unsafe-swiftshader",
]
if _NO_SANDBOX:
    _LAUNCH_ARGS.append("--no-sandbox")
LAUNCH_ARGS = tuple(_LAUNCH_ARGS)
# Room above the page for Chrome's tab strip and toolbar (about 80px) plus a
# little slack for an info bar, so the whole window fits the private desktop.
_DEFAULT_BROWSER_UI_HEIGHT = 110
# Pin the window to the desktop's top-left corner so it fills the mirror.
DESKTOP_LAUNCH_ARGS = (*LAUNCH_ARGS, "--window-position=0,0")


def headless() -> bool:
    """Return whether Chrome should run without a visible window.

    ``BROWSER_HEADLESS`` overrides the decision. When it is unset, Linux hosts
    without a ``DISPLAY`` default to headless. The API normally starts Xvfb at
    startup on such hosts (see :mod:`app.services.virtual_display`), which sets
    ``DISPLAY`` and keeps Chrome headed. Windows and macOS keep the headed
    default used for local development.
    """
    override = os.getenv("BROWSER_HEADLESS", "").strip().lower()
    if override in _TRUE_VALUES:
        return True
    if override in _FALSE_VALUES:
        return False
    return sys.platform.startswith("linux") and not os.getenv("DISPLAY")


def desktop_screen_size() -> tuple[int, int]:
    """Return the private desktop size: the browser window and nothing more.

    Playwright sizes a headed Chrome window to fit the viewport, so a desktop
    of the viewport plus Chrome's own UI lets the window fill the mirrored
    view instead of sitting in a corner of a much larger screen.
    ``DESKTOP_BROWSER_UI_HEIGHT`` adjusts the room left for Chrome's UI.
    """
    width, height = viewport_size()
    try:
        ui_height = int(
            os.getenv("DESKTOP_BROWSER_UI_HEIGHT", "").strip()
            or _DEFAULT_BROWSER_UI_HEIGHT
        )
    except ValueError:
        ui_height = _DEFAULT_BROWSER_UI_HEIGHT
    # Keep both even and reasonably large; some X servers dislike odd sizes.
    screen_width = max(640, width + width % 2)
    screen_height = max(480, height + max(0, ui_height))
    return screen_width, screen_height + screen_height % 2


def _parse_viewport(value: str) -> tuple[int, int]:
    """Parse a ``WIDTHxHEIGHT`` string into a positive pixel size.

    Raises:
        ValueError: If the value is not in ``WIDTHxHEIGHT`` form or either
            dimension is not positive.
    """
    try:
        width_text, height_text = value.lower().split("x", maxsplit=1)
        width = int(width_text)
        height = int(height_text)
    except ValueError as exc:
        raise ValueError(
            f"CAPTURE_VIEWPORT must look like 1280x720, got {value!r}."
        ) from exc

    if width <= 0 or height <= 0:
        raise ValueError(
            f"CAPTURE_VIEWPORT must be positive, got {value!r}."
        )
    return width, height


def viewport_size() -> tuple[int, int]:
    """Return the viewport shared by ROI drawing and screenshot capture.

    ``CAPTURE_VIEWPORT`` takes priority when it is set. A fixed size is
    required in production: the frontend ROI editor renders the game at this
    exact size, so the pixel offsets it saves line up with the frames captured
    by Playwright on the server.

    Without the override, fall back to three quarters of the primary display
    for local development, where the API and the operator share one screen.
    On Windows, ``GetSystemMetrics`` reports the display in the same virtual
    (CSS) pixels Chrome uses because Python runs DPI-unaware by default.
    """
    override = os.getenv("CAPTURE_VIEWPORT", "").strip()
    if override:
        return _parse_viewport(override)

    if sys.platform == "win32":
        try:
            user32 = ctypes.windll.user32
            width = int(user32.GetSystemMetrics(0))
            height = int(user32.GetSystemMetrics(1))
        except (AttributeError, OSError):
            width = height = 0
        if width > 0 and height > 0:
            return (
                max(1, round(width * VIEWPORT_RATIO)),
                max(1, round(height * VIEWPORT_RATIO)),
            )
    return FALLBACK_VIEWPORT
