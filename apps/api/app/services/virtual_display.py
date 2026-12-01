"""Virtual X display support for headed Chrome on Linux servers.

Provider games often reject headless browsers or render a blank WebGL canvas
when no GPU is available. On a Linux host without a desktop, this module starts
Xvfb once at API startup so every Playwright launch (screenshot capture, ROI
capture, and the live preview) uses a real headed Chrome window on a virtual
display instead of headless Chrome.

Set ``BROWSER_HEADLESS=true`` to keep headless Chrome and skip Xvfb. When
``DISPLAY`` is already set, the API uses the existing X server and does not
start another one.
"""

from __future__ import annotations

import atexit
import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from app.services.browser import viewport_size

logger = logging.getLogger(__name__)

_DISPLAY_START = 99
_DISPLAY_END = 120
_START_TIMEOUT_SECONDS = 5.0
_RETRY_ATTEMPTS = 3
_TRUE_VALUES = {"1", "true", "yes", "on"}

_process: subprocess.Popen[bytes] | None = None
_display_number: int | None = None


def _display_socket(display_number: int) -> Path:
    """Return the Unix socket path Xvfb creates for a display number."""
    return Path(f"/tmp/.X11-unix/X{display_number}")


def _display_is_running(display_number: int) -> bool:
    """Return whether an X server is already listening on a display."""
    return _display_socket(display_number).exists()


def _find_free_display() -> int:
    """Return the first display number that has no X server socket.

    Raises:
        RuntimeError: If every configured display number is in use.
    """
    for display_number in range(_DISPLAY_START, _DISPLAY_END):
        if not _display_is_running(display_number):
            return display_number
    raise RuntimeError(
        f"No free X display between {_DISPLAY_START} and {_DISPLAY_END - 1}."
    )


def _headless_requested() -> bool:
    """Return whether the operator explicitly asked for headless Chrome."""
    return os.getenv("BROWSER_HEADLESS", "").strip().lower() in _TRUE_VALUES


def _screen_size() -> str:
    """Return an Xvfb screen large enough for the capture viewport."""
    width, height = viewport_size()
    # Keep a desktop-sized screen for providers that expect a normal window
    # even when the capture viewport itself is smaller.
    return f"{max(1920, width)}x{max(1080, height)}x24"


def _start_xvfb(xvfb: str, display_number: int) -> subprocess.Popen[bytes] | None:
    """Start one Xvfb process and wait for its display socket.

    Returns:
        The running process, or ``None`` when Xvfb exited or never created the
        display socket.
    """
    process = subprocess.Popen(
        [
            xvfb,
            f":{display_number}",
            "-screen",
            "0",
            _screen_size(),
            "-nolisten",
            "tcp",
            # Chrome connects over the local socket only. Disabling X access
            # control avoids needing a separate xauth cookie file.
            "-ac",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + _START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            logger.warning(
                "Xvfb exited with code %s on display :%s.",
                process.returncode,
                display_number,
            )
            return None
        if _display_is_running(display_number):
            return process
        time.sleep(0.05)

    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    logger.warning(
        "Xvfb did not create display :%s within %.0f seconds.",
        display_number,
        _START_TIMEOUT_SECONDS,
    )
    return None


def ensure_virtual_display() -> bool:
    """Ensure Linux Chrome has an X display to draw into.

    Starts Xvfb when the host is Linux, ``DISPLAY`` is unset, and headless mode
    was not explicitly requested. Existing displays and non-Linux hosts are left
    untouched.

    Returns:
        ``True`` when an X display is available, including one that was already
        running. ``False`` when the host has no display, in which case callers
        fall back to headless Chrome.
    """
    global _process, _display_number

    if not sys.platform.startswith("linux"):
        return bool(os.getenv("DISPLAY"))
    if os.getenv("DISPLAY"):
        logger.info("Using existing X display %s.", os.environ["DISPLAY"])
        return True
    if _headless_requested():
        logger.info(
            "BROWSER_HEADLESS is set; skipping the Xvfb virtual display."
        )
        return False

    xvfb = shutil.which("Xvfb")
    if xvfb is None:
        logger.warning(
            "Xvfb is not installed, so Chrome will run headless. Install it "
            "with 'sudo apt install xvfb' and restart the API to render "
            "provider games on this server."
        )
        return False

    for _ in range(_RETRY_ATTEMPTS):
        try:
            display_number = _find_free_display()
        except RuntimeError as exc:
            logger.warning("Could not start Xvfb: %s", exc)
            return False

        process = _start_xvfb(xvfb, display_number)
        if process is None:
            # Another process may have claimed the display between the socket
            # check and the launch, so try the next free number.
            continue

        os.environ["DISPLAY"] = f":{display_number}"
        _process = process
        _display_number = display_number
        atexit.register(stop_virtual_display)
        logger.info("Started Xvfb on display :%s.", display_number)
        return True

    logger.warning("Could not start Xvfb after %s attempts.", _RETRY_ATTEMPTS)
    return False


def stop_virtual_display() -> None:
    """Stop the Xvfb process started by :func:`ensure_virtual_display`.

    Safe to call more than once. It is registered with :mod:`atexit` so a
    crashed or reloaded API process does not leave Xvfb behind.
    """
    global _process, _display_number

    process = _process
    display_number = _display_number
    _process = None
    _display_number = None
    if (
        display_number is not None
        and os.environ.get("DISPLAY") == f":{display_number}"
    ):
        os.environ.pop("DISPLAY", None)
    if process is None or process.poll() is not None:
        return

    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    logger.info("Stopped the Xvfb virtual display.")
