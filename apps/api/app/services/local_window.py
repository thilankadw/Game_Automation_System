"""Mirror a local headed Chrome window on Windows development machines.

On Linux the API gives each browser a private Xvfb desktop that the client
mirrors over VNC. Windows has no such virtual display: headed Chrome opens on
the developer's own screen. To still show the full browser window in the web
UI (address bar, tabs, minimize/maximize/close), this module finds the Chrome
window that this API process launched and captures it with ``PrintWindow``,
which works even when the window is behind other windows.

Every function here is blocking; call it through :func:`asyncio.to_thread`.
On other platforms the functions are harmless no-ops.
"""

from __future__ import annotations

import ctypes
import io
import os
import sys
import time

from PIL import Image

_IS_WINDOWS = sys.platform == "win32"
if _IS_WINDOWS:
    # wintypes is Windows-only; importing it elsewhere can fail outright.
    from ctypes import wintypes
_CHROME_WINDOW_CLASS = "Chrome_WidgetWin_1"
_PW_RENDERFULLCONTENT = 0x00000002
_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_TH32CS_SNAPPROCESS = 0x00000002
_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
_MAX_ANCESTOR_DEPTH = 6

if _IS_WINDOWS:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        _dwmapi: ctypes.WinDLL | None = ctypes.WinDLL("dwmapi")
    except OSError:
        _dwmapi = None

    _EnumWindowsProc = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
    )
    _user32.EnumWindows.argtypes = [_EnumWindowsProc, wintypes.LPARAM]
    _user32.EnumChildWindows.argtypes = [
        wintypes.HWND,
        _EnumWindowsProc,
        wintypes.LPARAM,
    ]
    _user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
    _user32.GetWindow.restype = wintypes.HWND
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetDC.argtypes = [wintypes.HWND]
    _user32.GetDC.restype = wintypes.HDC
    _user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.c_uint]
    _gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _gdi32.CreateCompatibleDC.restype = wintypes.HDC
    _gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    _gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    _gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _gdi32.SelectObject.restype = wintypes.HGDIOBJ
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi32.DeleteDC.argtypes = [wintypes.HDC]
    _gdi32.GetDIBits.argtypes = [
        wintypes.HDC,
        wintypes.HBITMAP,
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint,
    ]
    _kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    _kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    try:
        _user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        _user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        _HAS_DPI_CONTEXT = True
    except AttributeError:
        _HAS_DPI_CONTEXT = False


if _IS_WINDOWS:

    class _ProcessEntry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]


    class _BitmapInfoHeader(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", ctypes.c_long),
            ("biHeight", ctypes.c_long),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", ctypes.c_long),
            ("biYPelsPerMeter", ctypes.c_long),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]


def _parent_pids() -> dict[int, int]:
    """Map every running process ID to its parent process ID."""
    snapshot = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        return {}
    parents: dict[int, int] = {}
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(_ProcessEntry)
        ok = _kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            parents[int(entry.th32ProcessID)] = int(entry.th32ParentProcessID)
            ok = _kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        _kernel32.CloseHandle(snapshot)
    return parents


def _descends_from_this_process(pid: int, parents: dict[int, int]) -> bool:
    """Return whether ``pid`` was started (indirectly) by this API process.

    Playwright starts a Node driver, which starts Chrome, so the browser
    process is a grandchild of the API. Capture workers for network capture
    are separate processes, so their Chrome windows never match.
    """
    own_pid = os.getpid()
    current = pid
    for _ in range(_MAX_ANCESTOR_DEPTH):
        current = parents.get(current, 0)
        if current == 0:
            return False
        if current == own_pid:
            return True
    return False


def chrome_windows() -> set[int]:
    """Return handles of visible top-level Chrome windows owned by this API."""
    if not _IS_WINDOWS:
        return set()
    parents = _parent_pids()
    found: set[int] = set()
    class_name = ctypes.create_unicode_buffer(64)

    def visit(hwnd: int, _lparam: int) -> bool:
        if not _user32.IsWindowVisible(hwnd):
            return True
        if _user32.GetWindow(hwnd, 4):  # GW_OWNER: skip popups and bubbles.
            return True
        _user32.GetClassNameW(hwnd, class_name, len(class_name))
        if class_name.value != _CHROME_WINDOW_CLASS:
            return True
        if _user32.GetWindowTextLengthW(hwnd) == 0:
            return True
        pid = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if _descends_from_this_process(int(pid.value), parents):
            found.add(int(hwnd))
        return True

    _user32.EnumWindows(_EnumWindowsProc(visit), 0)
    return found


def find_new_chrome_window(
    existing: set[int], timeout: float = 5.0
) -> int | None:
    """Wait for a Chrome window that was not in ``existing`` and return it."""
    if not _IS_WINDOWS:
        return None
    deadline = time.monotonic() + timeout
    while True:
        new_windows = chrome_windows() - existing
        if new_windows:
            return min(new_windows)
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.1)


def window_exists(hwnd: int) -> bool:
    """Return whether a window handle still refers to an open window."""
    return _IS_WINDOWS and bool(_user32.IsWindow(hwnd))


def _visible_bounds(hwnd: int) -> tuple[wintypes.RECT, wintypes.RECT]:
    """Return the full window rect and the visible frame inside it.

    Windows 10/11 windows have invisible resize borders; DWM's extended frame
    bounds exclude them so the mirror has no transparent edges.
    """
    window_rect = wintypes.RECT()
    _user32.GetWindowRect(hwnd, ctypes.byref(window_rect))
    frame = wintypes.RECT()
    if _dwmapi is None or _dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        wintypes.DWORD(_DWMWA_EXTENDED_FRAME_BOUNDS),
        ctypes.byref(frame),
        ctypes.sizeof(frame),
    ) != 0:
        frame = window_rect
    return window_rect, frame


def capture_window_jpeg(hwnd: int, quality: int = 70) -> bytes | None:
    """Capture a whole window, title bar included, as a JPEG.

    Returns:
        JPEG bytes, or ``None`` when the window is closed or minimized.
    """
    if not _IS_WINDOWS or not _user32.IsWindow(hwnd) or _user32.IsIconic(hwnd):
        return None

    previous_context = None
    if _HAS_DPI_CONTEXT:
        # Physical pixels for this thread only, so a scaled display does not
        # crop the capture. Restored below because pool threads are reused.
        previous_context = _user32.SetThreadDpiAwarenessContext(
            ctypes.c_void_p(_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
        )
    screen_dc = memory_dc = bitmap = old_bitmap = None
    try:
        window_rect, frame = _visible_bounds(hwnd)
        width = window_rect.right - window_rect.left
        height = window_rect.bottom - window_rect.top
        if width <= 0 or height <= 0:
            return None

        screen_dc = _user32.GetDC(None)
        memory_dc = _gdi32.CreateCompatibleDC(screen_dc)
        bitmap = _gdi32.CreateCompatibleBitmap(screen_dc, width, height)
        old_bitmap = _gdi32.SelectObject(memory_dc, bitmap)
        if not _user32.PrintWindow(hwnd, memory_dc, _PW_RENDERFULLCONTENT):
            return None

        header = _BitmapInfoHeader()
        header.biSize = ctypes.sizeof(_BitmapInfoHeader)
        header.biWidth = width
        header.biHeight = -height  # Top-down rows.
        header.biPlanes = 1
        header.biBitCount = 32
        buffer = ctypes.create_string_buffer(width * height * 4)
        if not _gdi32.GetDIBits(
            memory_dc, bitmap, 0, height, buffer, ctypes.byref(header), 0
        ):
            return None

        image = Image.frombuffer(
            "RGB", (width, height), buffer, "raw", "BGRX", 0, 1
        )
        left = max(0, frame.left - window_rect.left)
        top = max(0, frame.top - window_rect.top)
        right = min(width, frame.right - window_rect.left)
        bottom = min(height, frame.bottom - window_rect.top)
        if right > left and bottom > top:
            image = image.crop((left, top, right, bottom))
        output = io.BytesIO()
        image.save(output, format="JPEG", quality=quality)
        return output.getvalue()
    finally:
        if old_bitmap is not None:
            _gdi32.SelectObject(memory_dc, old_bitmap)
        if bitmap is not None:
            _gdi32.DeleteObject(bitmap)
        if memory_dc is not None:
            _gdi32.DeleteDC(memory_dc)
        if screen_dc is not None:
            _user32.ReleaseDC(None, screen_dc)
        if previous_context is not None:
            _user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(previous_context))


# --- Input forwarding -------------------------------------------------------
#
# Input is posted to the Chrome window's message queue instead of being
# injected with SendInput, so the extraction window is never brought to the
# front over the app the operator is using, and the real cursor never moves.

_WM_KEYDOWN = 0x0100
_WM_KEYUP = 0x0101
_WM_CHAR = 0x0102
_WM_MOUSEMOVE = 0x0200
_WM_LBUTTONDOWN = 0x0201
_WM_LBUTTONUP = 0x0202
_WM_MOUSEWHEEL = 0x020A
_WM_MOUSEHWHEEL = 0x020E
_MK_LBUTTON = 0x0001
_WHEEL_DELTA = 120
_SW_RESTORE = 9

_VIRTUAL_KEYS: dict[str, int] = {
    "Backspace": 0x08,
    "Tab": 0x09,
    "Enter": 0x0D,
    "Escape": 0x1B,
    "Space": 0x20,
    "PageUp": 0x21,
    "PageDown": 0x22,
    "End": 0x23,
    "Home": 0x24,
    "ArrowLeft": 0x25,
    "ArrowUp": 0x26,
    "ArrowRight": 0x27,
    "ArrowDown": 0x28,
    "Delete": 0x2E,
}

if _IS_WINDOWS:
    _user32.PostMessageW.argtypes = [
        wintypes.HWND,
        ctypes.c_uint,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    _user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.MapVirtualKeyW.argtypes = [ctypes.c_uint, ctypes.c_uint]


def _make_lparam(low: int, high: int) -> int:
    """Pack two signed 16-bit values the way MAKELPARAM does."""
    return ((high & 0xFFFF) << 16) | (low & 0xFFFF)


def _key_lparam(virtual_key: int, key_up: bool) -> int:
    scan_code = _user32.MapVirtualKeyW(virtual_key, 0)
    value = 1 | (scan_code << 16)
    if key_up:
        value |= (1 << 30) | (1 << 31)
    return value


def _screen_point(hwnd: int, x: float, y: float) -> tuple[int, int]:
    """Map a normalized point on the mirrored frame to screen pixels."""
    _, frame = _visible_bounds(hwnd)
    width = max(1, frame.right - frame.left)
    height = max(1, frame.bottom - frame.top)
    return (
        frame.left + min(width - 1, max(0, round(x * width))),
        frame.top + min(height - 1, max(0, round(y * height))),
    )


def _client_point(hwnd: int, screen_x: int, screen_y: int) -> tuple[int, int]:
    origin = wintypes.POINT(0, 0)
    _user32.ClientToScreen(hwnd, ctypes.byref(origin))
    return screen_x - origin.x, screen_y - origin.y


def send_window_input(
    hwnd: int,
    action: str,
    *,
    x: float | None = None,
    y: float | None = None,
    key: str | None = None,
    text: str | None = None,
    delta_x: float = 0,
    delta_y: float = 0,
) -> bool:
    """Forward one click, scroll, key press, or text input to a window.

    Coordinates are normalized (0-1) over the mirrored frame, which includes
    the tab strip, address bar, and window buttons, so those can be clicked
    too. A minimized window is restored by any input.

    Returns:
        ``False`` when the window is gone or the input is not supported.
    """
    if not _IS_WINDOWS or not _user32.IsWindow(hwnd):
        return False

    previous_context = None
    if _HAS_DPI_CONTEXT:
        previous_context = _user32.SetThreadDpiAwarenessContext(
            ctypes.c_void_p(_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
        )
    try:
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, _SW_RESTORE)
            return True

        if action in {"click", "scroll"}:
            if x is None or y is None:
                return False
            screen_x, screen_y = _screen_point(hwnd, x, y)
            client_x, client_y = _client_point(hwnd, screen_x, screen_y)
            client = _make_lparam(client_x, client_y)
            if action == "click":
                _user32.PostMessageW(hwnd, _WM_MOUSEMOVE, 0, client)
                _user32.PostMessageW(hwnd, _WM_LBUTTONDOWN, _MK_LBUTTON, client)
                _user32.PostMessageW(hwnd, _WM_LBUTTONUP, 0, client)
                return True
            # Wheel messages carry screen coordinates. Browser wheel deltas
            # are in pixels; Windows expects notches of 120 per ~100 px.
            screen = _make_lparam(screen_x, screen_y)
            _user32.PostMessageW(hwnd, _WM_MOUSEMOVE, 0, client)
            if delta_y:
                notches = -round(delta_y / 100 * _WHEEL_DELTA) or (
                    -_WHEEL_DELTA if delta_y > 0 else _WHEEL_DELTA
                )
                _user32.PostMessageW(
                    hwnd, _WM_MOUSEWHEEL, (notches & 0xFFFF) << 16, screen
                )
            if delta_x:
                notches = round(delta_x / 100 * _WHEEL_DELTA) or (
                    _WHEEL_DELTA if delta_x > 0 else -_WHEEL_DELTA
                )
                _user32.PostMessageW(
                    hwnd, _WM_MOUSEHWHEEL, (notches & 0xFFFF) << 16, screen
                )
            return True

        if action == "press" and key is not None:
            virtual_key = _VIRTUAL_KEYS.get(key)
            if virtual_key is None:
                return False
            _user32.PostMessageW(
                hwnd, _WM_KEYDOWN, virtual_key, _key_lparam(virtual_key, False)
            )
            if key in {"Enter", "Tab", "Backspace", "Escape", "Space"}:
                char = {"Enter": "\r", "Tab": "\t", "Backspace": "\b",
                        "Escape": "\x1b", "Space": " "}[key]
                _user32.PostMessageW(hwnd, _WM_CHAR, ord(char), 1)
            _user32.PostMessageW(
                hwnd, _WM_KEYUP, virtual_key, _key_lparam(virtual_key, True)
            )
            return True

        if action == "type" and text is not None:
            encoded = text.encode("utf-16-le")
            for index in range(0, len(encoded), 2):
                code_unit = int.from_bytes(encoded[index : index + 2], "little")
                _user32.PostMessageW(hwnd, _WM_CHAR, code_unit, 1)
            return True
        return False
    finally:
        if previous_context is not None:
            _user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(previous_context))


_CONTENT_WINDOW_CLASS = "Chrome_RenderWidgetHostHWND"


def content_point(hwnd: int, x: float, y: float) -> tuple[float, float] | None:
    """Map a point on the mirrored frame to a 0-1 point in the web page area.

    Chrome reroutes posted wheel messages to whatever window is under the
    real cursor (usually the operator's own browser), so wheel input must be
    sent through the page instead. This finds Chrome's web-content child
    window and returns where the point falls inside it.

    Returns:
        ``(fx, fy)`` within the page area, or ``None`` when the point is on
        the browser's own UI (tabs, address bar) or the window is gone.
    """
    if not _IS_WINDOWS or not _user32.IsWindow(hwnd):
        return None
    previous_context = None
    if _HAS_DPI_CONTEXT:
        previous_context = _user32.SetThreadDpiAwarenessContext(
            ctypes.c_void_p(_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
        )
    try:
        best: tuple[int, wintypes.RECT] | None = None
        class_name = ctypes.create_unicode_buffer(64)

        def visit(child: int, _lparam: int) -> bool:
            nonlocal best
            if not _user32.IsWindowVisible(child):
                return True
            _user32.GetClassNameW(child, class_name, len(class_name))
            if class_name.value != _CONTENT_WINDOW_CLASS:
                return True
            rect = wintypes.RECT()
            _user32.GetWindowRect(child, ctypes.byref(rect))
            area = (rect.right - rect.left) * (rect.bottom - rect.top)
            if area > 0 and (best is None or area > best[0]):
                best = (area, rect)
            return True

        _user32.EnumChildWindows(hwnd, _EnumWindowsProc(visit), 0)
        if best is None:
            return None
        rect = best[1]
        screen_x, screen_y = _screen_point(hwnd, x, y)
        width = rect.right - rect.left
        height = rect.bottom - rect.top
        fx = (screen_x - rect.left) / width
        fy = (screen_y - rect.top) / height
        if not (0 <= fx <= 1 and 0 <= fy <= 1):
            return None
        return fx, fy
    finally:
        if previous_context is not None:
            _user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(previous_context))
