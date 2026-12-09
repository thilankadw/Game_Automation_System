"""Private virtual desktops for interactive network capture sessions."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass

from app.services.browser import desktop_screen_size

_DISPLAY_START = 100
_DISPLAY_END = 600
_DISPLAY_STARTUP_TIMEOUT = 5.0
_VNC_STARTUP_TIMEOUT = 5.0


def _stop_processes(processes: list[subprocess.Popen[bytes]]) -> None:
    for process in reversed(processes):
        if process.poll() is not None:
            continue
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)


@dataclass
class NetworkCaptureDesktop:
    display: str
    port: int
    processes: list[subprocess.Popen[bytes]]
    previous_display: str | None

    def stop(self) -> None:
        """Stop the VNC server, window manager, and private X server."""
        _stop_processes(self.processes)
        if os.environ.get("DISPLAY") == self.display:
            if self.previous_display is None:
                os.environ.pop("DISPLAY", None)
            else:
                os.environ["DISPLAY"] = self.previous_display


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _wait_for_process(
    process: subprocess.Popen[bytes],
    timeout: float,
    ready: Callable[[], bool],
) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False
        if ready():
            return True
        time.sleep(0.05)
    return False


def _port_is_listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
        client.settimeout(0.2)
        return client.connect_ex(("127.0.0.1", port)) == 0


def start_network_capture_desktop(
    *, set_display_env: bool = True
) -> NetworkCaptureDesktop | None:
    """Start an isolated Linux desktop, or skip it when headless is requested.

    Args:
        set_display_env: Point this process's ``DISPLAY`` at the new desktop.
            Capture workers run in their own process and rely on this. Callers
            inside the shared API process (web extraction) pass ``False`` and
            hand the display to Chrome explicitly, so other browsers launched
            by the API keep using the server display.
    """
    if not sys.platform.startswith("linux"):
        return None
    if os.getenv("BROWSER_HEADLESS", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }:
        return None

    binaries = {
        name: shutil.which(name)
        for name in ("Xvfb", "openbox", "x11vnc")
    }
    missing = [name for name, path in binaries.items() if path is None]
    if missing:
        raise RuntimeError(
            "Missing desktop components: "
            + ", ".join(missing)
            + ". Install Xvfb, Openbox, and x11vnc."
        )

    previous_display = os.environ.get("DISPLAY")
    screen_width, screen_height = desktop_screen_size()
    for display_number in range(_DISPLAY_START, _DISPLAY_END):
        display = f":{display_number}"
        socket_path = f"/tmp/.X11-unix/X{display_number}"
        lock_path = f"/tmp/.X{display_number}-lock"
        if os.path.exists(socket_path) or os.path.exists(lock_path):
            continue

        processes: list[subprocess.Popen[bytes]] = []
        started = False
        try:
            xvfb = subprocess.Popen(
                [
                    binaries["Xvfb"],
                    display,
                    "-screen",
                    "0",
                    f"{screen_width}x{screen_height}x24",
                    "-nolisten",
                    "tcp",
                    "-ac",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            processes.append(xvfb)
            if not _wait_for_process(
                xvfb,
                _DISPLAY_STARTUP_TIMEOUT,
                lambda socket_path=socket_path: os.path.exists(socket_path),
            ):
                continue

            environment = os.environ.copy()
            environment["DISPLAY"] = display
            openbox = subprocess.Popen(
                [binaries["openbox"], "--sm-disable"],
                env=environment,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            processes.append(openbox)
            if not _wait_for_process(openbox, 0.5, lambda: True):
                continue

            port = _free_tcp_port()
            x11vnc = subprocess.Popen(
                [
                    binaries["x11vnc"],
                    "-display",
                    display,
                    "-rfbport",
                    str(port),
                    "-localhost",
                    "-nopw",
                    "-forever",
                    "-shared",
                    "-noxdamage",
                    "-repeat",
                    "-quiet",
                ],
                env=environment,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            processes.append(x11vnc)
            if not _wait_for_process(
                x11vnc,
                _VNC_STARTUP_TIMEOUT,
                lambda port=port: _port_is_listening(port),
            ):
                continue

            if set_display_env:
                os.environ["DISPLAY"] = display
            started = True
            return NetworkCaptureDesktop(
                display=display,
                port=port,
                processes=processes,
                previous_display=previous_display,
            )
        finally:
            if not started:
                _stop_processes(processes)

    raise RuntimeError("Could not start an unused private Xvfb display.")
