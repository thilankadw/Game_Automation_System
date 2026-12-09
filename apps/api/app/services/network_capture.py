"""Live game network capture with server-side browser previews."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import multiprocessing
import os
import re
import shutil
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from multiprocessing.connection import Connection
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from urllib.parse import urlsplit

from fastapi import HTTPException, status
from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    Request,
    WebSocket,
    async_playwright,
)
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Response as BrowserResponse
from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import NETWORK_LOG_DIR
from app.models.game_provider import GameProvider
from app.schemas.screenshot_capture import ScreenshotCaptureInput
from app.services import games as game_service
from app.services.browser import (
    DESKTOP_LAUNCH_ARGS,
    LAUNCH_ARGS,
    headless,
    viewport_size,
)
from app.services.network_capture_desktop import (
    NetworkCaptureDesktop,
    start_network_capture_desktop,
)

logger = logging.getLogger(__name__)

_NAVIGATION_TIMEOUT_MS = 60_000
_PREVIEW_IDLE_TIMEOUT_SECONDS = 120
_PREVIEW_REFRESH_SECONDS = 0.5
_WORKER_MANIFEST_REFRESH_SECONDS = 2
_MAX_ACTIVE_SESSIONS = 50
_MAX_SESSIONS = 500
_MAX_RECORDS = 100_000
_MAX_LOG_BYTES = 256 * 1024 * 1024
_MAX_BODY_BYTES = 2 * 1024 * 1024
_SUMMARY_EVERY_SECONDS = 300
_SESSION_ID_RE = re.compile(r"^[a-f0-9]{32}$")
_URL_IN_ERROR_RE = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}
_STATIC_EXTENSIONS = (
    ".aac", ".atlas", ".avif", ".basis", ".bmp", ".css", ".eot", ".fnt",
    ".gif", ".ico", ".jpeg", ".jpg", ".js", ".ktx", ".ktx2", ".m4a",
    ".map", ".mjs", ".mp3", ".mp4", ".ogg", ".otf", ".png", ".skel",
    ".svg", ".ttf", ".wasm", ".wav", ".webm", ".webp", ".woff", ".woff2",
)
_STATIC_CONTENT_TYPES = (
    "audio/",
    "font/",
    "image/",
    "text/css",
    "video/",
)
_NOISE_HOSTS = (
    "challenges.cloudflare.com",
    "cloudflareinsights.com",
    "doubleclick.net",
    "facebook.com",
    "facebook.net",
    "firefox-portal-detection.com",
    "google-analytics.com",
    "google.com",
    "googleapis.com",
    "googlevideo.com",
    "gstatic.com",
    "googletagmanager.com",
    "mozilla.com",
    "mozilla.net",
    "mozilla.org",
    "mozgcp.net",
    "mozilla-ohttp.fastly-edge.com",
    "scdn.co",
    "sentry.io",
    "spotify.com",
    "spotifycdn.com",
    "withgoogle.com",
    "yandex.ru",
    "youtube.com",
    "ytimg.com",
)
_NOISE_PATHS = ("/cdn-cgi/",)
_CATALOG_HOSTS = ("slotcatalog.com",)
_SENSITIVE_HEADERS = {
    "authorization",
    "cookie",
    "proxy-authorization",
    "set-cookie",
    "x-api-key",
}
_ALLOWED_KEYS = {
    "ArrowDown", "ArrowLeft", "ArrowRight", "ArrowUp", "Backspace",
    "Delete", "End", "Enter", "Escape", "Home", "PageDown", "PageUp",
    "Space", "Tab",
}


@dataclass
class NetworkCaptureSession:
    """A live browser session whose game traffic is saved in its own folder."""

    id: str
    game_id: int | None
    game_name: str
    url: str
    folder: Path
    provider_name: str = "Unknown Provider"
    status: str = "starting"
    record_count: int = 0
    error: str | None = None
    warning: str | None = None
    stop_reason: str | None = field(default=None, repr=False)
    preview_image: bytes | None = field(default=None, repr=False)
    desktop_port: int | None = field(default=None, repr=False)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None
    last_preview_access: datetime = field(
        default_factory=lambda: datetime.now(UTC), repr=False
    )
    context: BrowserContext | None = field(default=None, repr=False)
    page: Page | None = field(default=None, repr=False)
    stop_event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    task: asyncio.Task[None] | None = field(default=None, repr=False)
    page_ids: set[int] = field(default_factory=set, repr=False)
    response_tasks: set[asyncio.Task[None]] = field(
        default_factory=set, repr=False
    )
    log_bytes: int = 0
    legacy_record_count: int = 0
    legacy_log_bytes: int = 0
    log_files: list[str] = field(default_factory=list)
    logs_deleted: bool = False
    record_counts: dict[str, int] = field(
        default_factory=lambda: {"GET": 0, "POST": 0, "WS": 0}
    )
    skipped_static: int = 0
    skipped_noise: int = 0
    tracker_errors: int = 0
    launch_chain: list[str] = field(default_factory=list)
    last_summary_write: float = 0

    @property
    def log_filename(self) -> str:
        """Return the downloadable archive filename."""
        return "logs.zip"

    @property
    def preview_available(self) -> bool:
        """Return whether a current browser preview frame is available."""
        return self.preview_image is not None

    @property
    def desktop_available(self) -> bool:
        """Return whether this live session has an isolated remote desktop."""
        return self.desktop_port is not None


@dataclass
class NetworkCaptureWorker:
    """Parent-process handle for one isolated game capture worker."""

    process: multiprocessing.Process
    connection: Connection
    send_lock: threading.Lock = field(default_factory=threading.Lock)
    pending_inputs: dict[str, asyncio.Future[None]] = field(default_factory=dict)


async def _wait_for_worker_command(connection: Connection) -> bool:
    """Wait for a worker command without blocking the browser event loop."""
    return await asyncio.to_thread(
        connection.poll, _PREVIEW_REFRESH_SECONDS
    )


def _redact_urls(value: str | None) -> str:
    """Keep URLs and their potentially sensitive query strings out of logs."""
    if value is None:
        return ""
    return _URL_IN_ERROR_RE.sub("<url>", value)


class NetworkCaptureManager:
    """Owns capture worker processes and their persisted log folders."""

    def __init__(self) -> None:
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._browser_display: str | None = None
        self._sessions: dict[str, NetworkCaptureSession] = {}
        self._session_folders: dict[str, Path] = {}
        self._workers: dict[str, NetworkCaptureWorker] = {}
        self._browser_lock = asyncio.Lock()
        self._session_lock = asyncio.Lock()

    async def _ensure_browser(self, display: str | None = None) -> Browser:
        """Return this worker's Playwright browser, launching it if needed.

        Args:
            display: X11 display owned by this capture. When set, Chrome is
                launched explicitly on that display so x11vnc streams the same
                screen the browser is drawn on.
        """
        async with self._browser_lock:
            if self._playwright is None:
                try:
                    self._playwright = await async_playwright().start()
                except NotImplementedError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail=(
                            "Playwright needs a Proactor event loop on Windows. "
                            "Restart uvicorn with --loop none."
                        ),
                    ) from exc

            if (
                self._browser is not None
                and self._browser.is_connected()
                and self._browser_display == display
            ):
                return self._browser

            if self._browser is not None:
                # A browser created before the private display existed would
                # keep drawing on the old screen while noVNC watches the new one.
                await self._browser.close()
                self._browser = None

            launch_env = os.environ.copy()
            if display is not None:
                launch_env["DISPLAY"] = display
            launch_headless = False if display is not None else headless()
            logger.info(
                "Launching network capture browser display=%s headless=%s",
                display,
                launch_headless,
            )
            try:
                self._browser = await self._playwright.chromium.launch(
                    channel="chrome",
                    headless=launch_headless,
                    args=list(
                        DESKTOP_LAUNCH_ARGS if display is not None else LAUNCH_ARGS
                    ),
                    ignore_default_args=["--enable-automation"],
                    env=launch_env,
                )
            except PlaywrightError as exc:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"Could not launch Google Chrome: {exc}",
                ) from exc
            self._browser_display = display
            return self._browser

    async def start_session(
        self,
        db: AsyncSession,
        game_id: int | None,
        game_name: str | None = None,
        url: str | None = None,
        provider_name: str | None = None,
    ) -> tuple[NetworkCaptureSession, bool]:
        """Open a stored game URL and start capturing its HTTP and WS traffic.

        Args:
            db: Active database session used to load the game.
            game_id: Optional catalog game primary key.
            game_name: Name from an uploaded CSV job when no catalog game is
                selected.
            url: HTTP(S) launch URL from an uploaded CSV job.
            provider_name: Provider from the uploaded CSV when no catalog
                game is selected.

        Returns:
            The active session and whether an existing session was reused.

        Raises:
            HTTPException: If the game is missing, storage is unavailable, or
                the active-session limit has been reached.
        """
        if game_id is not None:
            game = await game_service.get_game(db, game_id)
            provider = await db.get(GameProvider, game.game_provider_id)
            if provider is None:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Could not determine the game provider.",
                )
            resolved_game_id = game.id
            resolved_game_name = game.name
            resolved_url = game.url
            resolved_provider_name = provider.name
        else:
            if not game_name or not url:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="A CSV game name and URL are required.",
                )
            resolved_game_id = None
            resolved_game_name = game_name.strip()
            resolved_url = url
            resolved_provider_name = (provider_name or "").strip() or "Unknown Provider"
        try:
            parts = urlsplit(resolved_url)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="The game URL is invalid.",
            ) from exc
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    "The game URL must be HTTP(S) and must not contain "
                    "credentials."
                ),
            )
        async with self._session_lock:
            existing = next(
                (
                    session
                    for session in self._sessions.values()
                    if session.game_id == resolved_game_id
                    and session.game_name == resolved_game_name
                    and session.provider_name == resolved_provider_name
                    and session.url == resolved_url
                    and session.status in {"starting", "running"}
                ),
                None,
            )
            if existing is not None:
                return existing, True

            active_count = sum(
                session.status in {"starting", "running"}
                for session in self._sessions.values()
            )
            if active_count >= _MAX_ACTIVE_SESSIONS:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"At most {_MAX_ACTIVE_SESSIONS} network captures "
                        "can run at once."
                    ),
                )

            session_id = uuid.uuid4().hex
            session_date = datetime.now(UTC).strftime("%Y-%m-%d")
            provider_folder = self._safe_folder_name(
                resolved_provider_name, fallback="unknown_provider"
            )
            game_folder = self._safe_folder_name(
                resolved_game_name, fallback="unknown_game"
            )
            session_folder = (
                NETWORK_LOG_DIR
                / provider_folder
                / game_folder
                / session_date
                / session_id
            )
            try:
                session_folder.mkdir(parents=True, exist_ok=False)
            except OSError as exc:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Could not create the network log folder: {exc}",
                ) from exc

            session = NetworkCaptureSession(
                id=session_id,
                game_id=resolved_game_id,
                game_name=resolved_game_name,
                url=resolved_url,
                folder=session_folder,
                provider_name=resolved_provider_name,
            )
            self._sessions[session.id] = session
            self._session_folders[session.id] = session_folder
            self._prune()
            self._write_manifest(session)
            try:
                self._start_worker(session)
            except (OSError, RuntimeError, ValueError) as exc:
                session.status = "failed"
                session.error = f"Could not start the capture worker: {exc}"
                session.finished_at = datetime.now(UTC)
                self._write_summary(session)
                self._write_manifest(session)
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=session.error,
                ) from exc
            return session, False

    def _start_worker(self, session: NetworkCaptureSession) -> None:
        """Spawn an isolated browser worker for this game session."""
        process_context = multiprocessing.get_context("spawn")
        parent_connection, child_connection = process_context.Pipe(duplex=True)
        process = process_context.Process(
            target=_network_capture_worker,
            args=(
                session.id,
                session.game_id,
                session.game_name,
                session.url,
                str(session.folder),
                session.created_at.isoformat(),
                child_connection,
            ),
            name=f"network-capture-{session.id[:8]}",
        )
        try:
            process.start()
        except (OSError, RuntimeError, ValueError):
            parent_connection.close()
            child_connection.close()
            raise
        child_connection.close()
        worker = NetworkCaptureWorker(
            process=process, connection=parent_connection
        )
        self._workers[session.id] = worker
        session.task = asyncio.create_task(self._monitor_worker(session, worker))

    async def _monitor_worker(
        self,
        session: NetworkCaptureSession,
        worker: NetworkCaptureWorker,
    ) -> None:
        """Relay worker previews and state into the API process."""
        try:
            while worker.process.is_alive():
                try:
                    has_message = await asyncio.to_thread(
                        worker.connection.poll, 0.2
                    )
                except (EOFError, OSError) as exc:
                    logger.warning(
                        "Capture worker pipe closed for %s: %s",
                        session.id,
                        exc,
                    )
                    break
                if has_message:
                    self._drain_worker_messages(session, worker)
        except (EOFError, OSError) as exc:
            logger.warning(
                "Capture worker communication failed for %s: %s",
                session.id,
                exc,
            )
        finally:
            await asyncio.to_thread(worker.process.join, 15)
            if worker.process.is_alive():
                logger.error(
                    "Network capture worker did not exit after stop "
                    "session_id=%s pid=%s status=%s",
                    session.id,
                    worker.process.pid,
                    session.status,
                )
                worker.process.terminate()
                await asyncio.to_thread(worker.process.join)
            try:
                while worker.connection.poll():
                    self._drain_worker_messages(session, worker)
            except (EOFError, OSError):
                pass
            if session.status in {"starting", "running"}:
                session.status = "failed"
                session.stop_reason = "worker_exited_without_final_state"
                session.error = (
                    "The capture worker exited without reporting a final state "
                    f"(exit code {worker.process.exitcode})."
                )
            if session.finished_at is None:
                session.finished_at = datetime.now(UTC)
            logger.info(
                "Network capture worker exited session_id=%s status=%s "
                "stop_reason=%s exit_code=%s records=%s record_counts=%s "
                "tracker_errors=%s error=%s",
                session.id,
                session.status,
                session.stop_reason or "not_reported",
                worker.process.exitcode,
                session.record_count,
                session.record_counts,
                session.tracker_errors,
                _redact_urls(session.error),
            )
            self._write_summary(session)
            self._write_manifest(session)
            for future in worker.pending_inputs.values():
                if not future.done():
                    future.set_exception(
                        HTTPException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail="The capture worker is no longer available.",
                        )
                    )
            worker.pending_inputs.clear()
            self._workers.pop(session.id, None)
            worker.connection.close()
            worker.process.close()

    def _drain_worker_messages(
        self,
        session: NetworkCaptureSession,
        worker: NetworkCaptureWorker,
    ) -> None:
        """Apply every pending state or input response from one worker."""
        while worker.connection.poll():
            try:
                message = worker.connection.recv()
            except (EOFError, OSError):
                return
            if message["type"] == "update":
                session.status = message["status"]
                session.record_count = message["record_count"]
                session.record_counts = message["record_counts"]
                session.log_files = message["log_files"]
                session.skipped_static = message["skipped_static"]
                session.skipped_noise = message["skipped_noise"]
                session.tracker_errors = message["tracker_errors"]
                session.warning = message["warning"]
                session.error = message["error"]
                session.stop_reason = message.get("stop_reason")
                session.preview_image = message["preview_image"]
                session.desktop_port = message.get("desktop_port")
                session.launch_chain = message["launch_chain"]
                session.finished_at = message["finished_at"]
            elif message["type"] == "input_result":
                future = worker.pending_inputs.pop(message["id"], None)
                if future is None or future.done():
                    continue
                if message["error"] is not None:
                    future.set_exception(
                        HTTPException(
                            status_code=message["status_code"],
                            detail=message["error"],
                        )
                    )
                else:
                    future.set_result(None)

    @staticmethod
    def _send_worker_command(
        worker: NetworkCaptureWorker, message: dict[str, Any]
    ) -> None:
        """Serialize commands sent to a worker over its private pipe."""
        with worker.send_lock:
            worker.connection.send(message)

    def _attach_page(
        self, session: NetworkCaptureSession, page: Page
    ) -> None:
        """Track network events and preview state for a game or popup page."""
        page_key = id(page)
        if page_key in session.page_ids:
            return
        session.page_ids.add(page_key)
        session.page = page
        page.on(
            "response",
            lambda response: self._schedule(
                session, self._record_response(session, response)
            ),
        )
        page.on(
            "requestfailed",
            lambda request: self._schedule(
                session, self._record_failed_request(session, request)
            ),
        )
        page.on(
            "websocket",
            lambda websocket: self._attach_websocket(session, websocket),
        )
        page.on(
            "framenavigated",
            lambda frame: self._record_navigation(session, page, frame),
        )
        page.on("close", lambda: self._select_open_page(session))

    @staticmethod
    def _record_navigation(
        session: NetworkCaptureSession, page: Page, frame: Any
    ) -> None:
        """Retain the main-frame redirect chain for save.py-style metadata."""
        if frame != page.main_frame or not frame.url or frame.url == session.url:
            return
        if frame.url not in session.launch_chain and len(session.launch_chain) < 5:
            session.launch_chain.append(frame.url)

    def _select_open_page(self, session: NetworkCaptureSession) -> None:
        """Keep the live preview on the most recently opened non-closed page."""
        if session.context is None:
            session.page = None
            return
        session.page = next(
            (
                page
                for page in reversed(session.context.pages)
                if not page.is_closed()
            ),
            None,
        )

    def _schedule(
        self, session: NetworkCaptureSession, coroutine: Any
    ) -> None:
        """Run an event callback and keep its failure visible on the session."""
        task = asyncio.create_task(coroutine)
        session.response_tasks.add(task)

        def finish(completed: asyncio.Task[None]) -> None:
            session.response_tasks.discard(completed)
            if completed.cancelled():
                return
            error = completed.exception()
            if error is not None:
                session.tracker_errors += 1
                logger.error(
                    "Network capture event failed for session %s",
                    session.id,
                    exc_info=(
                        type(error),
                        error,
                        error.__traceback__,
                    ),
                )
                session.warning = (
                    f"A network event could not be written: {error}"
                )

        task.add_done_callback(finish)

    def _attach_websocket(
        self, session: NetworkCaptureSession, websocket: WebSocket
    ) -> None:
        """Save client and server frames from a game WebSocket."""
        websocket.on(
            "framesent",
            lambda payload: self._record_websocket_frame(
                session, websocket.url, payload, from_client=True
            ),
        )
        websocket.on(
            "framereceived",
            lambda payload: self._record_websocket_frame(
                session, websocket.url, payload, from_client=False
            ),
        )
        websocket.on(
            "socketerror",
            lambda error: self._set_warning(
                session, f"WebSocket error: {error}"
            ),
        )

    async def _record_response(
        self, session: NetworkCaptureSession, response: BrowserResponse
    ) -> None:
        """Write each HTTP pair to the legacy copy and eligible pairs to the main logs."""
        request = response.request
        if request.method not in {"GET", "POST"}:
            return

        request_headers = await request.all_headers()
        response_headers = await response.all_headers()
        content_type = response_headers.get("content-type", "")
        conn_address: Any = self._host_of(request.url)
        try:
            server_address = await response.server_addr()
        except PlaywrightError:
            server_address = None
        if server_address:
            conn_address = (
                server_address.get("ipAddress"),
                server_address.get("port"),
            )

        request_body = request.post_data_buffer
        if request_body is None and request.method == "GET":
            parts = urlsplit(request.url)
            request_body = (
                f"{parts.path}?{parts.query}" if parts.query else parts.path
            ).encode("utf-8")

        record: dict[str, Any] = {
            "connAddress": conn_address,
            "type": request.method,
            "url": request.url,
            "host": self._host_of(request.url),
            "ts": self._request_timestamp(request),
            "requestHeaders": self._format_headers(request_headers),
            "responseHeaders": self._format_headers(response_headers),
            "status": response.status,
        }
        self._add_payload(record, "requestBody", request_body)

        content_length = response_headers.get("content-length")
        if content_length and content_length.isdigit():
            if int(content_length) > _MAX_BODY_BYTES:
                record["bodyUnavailable"] = True
                record["responseBodyTruncated"] = True
            else:
                await self._add_response_body(record, response)
        else:
            await self._add_response_body(record, response)

        self._write_legacy_record(session, record)
        reason = self._filter_reason(
            request.url, request.resource_type, content_type
        )
        if reason is not None:
            self._count_skipped(session, reason)
            return
        self._write_record(session, record)

    async def _add_response_body(
        self, record: dict[str, Any], response: BrowserResponse
    ) -> None:
        """Read a response body while keeping each saved record bounded."""
        try:
            body = await response.body()
        except PlaywrightError:
            record["bodyUnavailable"] = True
            return
        self._add_payload(record, "responseBody", body)

    @staticmethod
    def _request_timestamp(request: Request) -> float:
        """Return the browser's request start time as epoch seconds."""
        start_time = request.timing.get("startTime")
        if isinstance(start_time, (int, float)) and start_time > 0:
            return start_time / 1000
        return time.time()

    async def _record_failed_request(
        self, session: NetworkCaptureSession, request: Request
    ) -> None:
        """Record a request that failed before receiving an HTTP response."""
        if request.method not in {"GET", "POST"}:
            return
        reason = self._filter_reason(request.url, request.resource_type, "")
        if reason is not None:
            self._count_skipped(session, reason)
            return
        headers = await request.all_headers()
        body = request.post_data_buffer
        if body is None and request.method == "GET":
            parts = urlsplit(request.url)
            body = (
                f"{parts.path}?{parts.query}" if parts.query else parts.path
            ).encode("utf-8")
        record: dict[str, Any] = {
            "connAddress": self._host_of(request.url),
            "type": request.method,
            "url": request.url,
            "host": self._host_of(request.url),
            "ts": time.time(),
            "requestHeaders": self._format_headers(headers),
            "responseHeaders": "",
            "responseBody": "",
            "bodyUnavailable": True,
            "error": request.failure or "Request failed",
        }
        self._add_payload(record, "requestBody", body)
        self._write_record(session, record)

    def _record_websocket_frame(
        self,
        session: NetworkCaptureSession,
        url: str,
        payload: str | bytes,
        *,
        from_client: bool,
    ) -> None:
        """Write every frame to the legacy copy and eligible frames to the main logs."""
        record: dict[str, Any] = {
            "connAddress": self._host_of(url),
            "type": "WS",
            "url": url,
            "host": self._host_of(url),
            "ts": time.time(),
        }
        timestamp_header = f"WS&timestamp={record['ts']}"
        if from_client:
            record["requestHeaders"] = timestamp_header
            record["responseHeaders"] = ""
            self._add_payload(record, "requestBody", payload)
        else:
            record["requestHeaders"] = ""
            record["responseHeaders"] = timestamp_header
            self._add_payload(record, "responseBody", payload)
        self._write_legacy_record(session, record)
        reason = self._filter_reason(url, "websocket", "")
        if reason is not None:
            self._count_skipped(session, reason)
            return
        self._write_record(session, record)

    @staticmethod
    def _add_payload(
        record: dict[str, Any], field_name: str, payload: str | bytes | None
    ) -> None:
        """Store text directly and retain exact bytes for binary payloads."""
        if payload is None:
            record[field_name] = ""
            return
        raw = payload.encode("utf-8") if isinstance(payload, str) else payload
        truncated = len(raw) > _MAX_BODY_BYTES
        raw = raw[:_MAX_BODY_BYTES]
        try:
            record[field_name] = raw.decode("utf-8")
        except UnicodeDecodeError:
            record[field_name] = raw.decode("utf-8", errors="replace")
            record[f"{field_name}Base64"] = base64.b64encode(raw).decode("ascii")
            record[f"{field_name}Encoding"] = "base64"
        if truncated:
            record[f"{field_name}Truncated"] = True

    @staticmethod
    def _format_headers(headers: dict[str, str]) -> str:
        """Format headers while excluding values that authenticate a session."""
        return "\n".join(
            f"{name}: {value}"
            for name, value in headers.items()
            if name.lower() not in _SENSITIVE_HEADERS
        )

    @staticmethod
    def _host_of(url: str) -> str:
        """Return a lower-case hostname for a request URL."""
        try:
            return urlsplit(url).hostname or ""
        except ValueError:
            return ""

    @classmethod
    def _filter_reason(
        cls, url: str, resource_type: str, content_type: str
    ) -> str | None:
        """Classify static and analytics requests excluded from game logs."""
        host = cls._host_of(url)
        if any(host == item or host.endswith(f".{item}") for item in _NOISE_HOSTS):
            return "noise"
        if any(host == item or host.endswith(f".{item}") for item in _CATALOG_HOSTS):
            return "noise"
        try:
            parts = urlsplit(url)
            path = parts.path.lower()
        except ValueError:
            parts = None
            path = ""
        if parts is not None and any(
            noise_path in path for noise_path in _NOISE_PATHS
        ):
            return "noise"
        if path.endswith(_STATIC_EXTENSIONS):
            return "static"
        if resource_type in {"font", "image", "media", "stylesheet"} or any(
            content_type.lower().startswith(item)
            for item in _STATIC_CONTENT_TYPES
        ):
            return "static"
        return None

    @staticmethod
    def _count_skipped(session: NetworkCaptureSession, reason: str) -> None:
        if reason == "noise":
            session.skipped_noise += 1
        elif reason == "static":
            session.skipped_static += 1

    def _write_record(
        self, session: NetworkCaptureSession, record: dict[str, Any]
    ) -> None:
        """Append a save.py-compatible record to its method/game log."""
        if session.record_count >= _MAX_RECORDS:
            self._set_warning(session, "The session reached its record limit.")
            return
        record_type = str(record.get("type", "GET")).upper()
        if record_type not in {"GET", "POST", "WS"}:
            return
        record["launch"] = {
            "game": session.game_name,
            "gameSource": "catalog" if session.game_id is not None else "csv",
            "domain": self._registrable_domain(self._host_of(session.url)),
            "url": session.url,
            "chain": list(session.launch_chain),
            "catalogPage": None,
            "token": None,
            "launchTs": session.created_at.timestamp(),
        }
        launch_domain = self._registrable_domain(self._host_of(session.url))
        filename = self._log_filename(session, record_type, launch_domain)
        path = session.folder / filename
        try:
            serialized = json.dumps(
                record, ensure_ascii=False, separators=(",", ":"), default=str
            )
            encoded_size = len(serialized.encode("utf-8")) + 2
            if session.log_bytes + encoded_size > _MAX_LOG_BYTES:
                self._set_warning(session, "The session reached its log size limit.")
                return
            with path.open("a", encoding="utf-8", newline="\n") as log_file:
                log_file.write(f"{serialized},\n")
            session.record_count += 1
            session.log_bytes += encoded_size
            session.record_counts[record_type] += 1
            if filename not in session.log_files:
                session.log_files.append(filename)
                session.log_files.sort()
            if time.monotonic() - session.last_summary_write >= _SUMMARY_EVERY_SECONDS:
                self._write_summary(session)
        except OSError as exc:
            self._set_warning(session, f"Could not write a network log record: {exc}")

    def _write_legacy_record(
        self, session: NetworkCaptureSession, record: dict[str, Any]
    ) -> None:
        """Persist the unfiltered save.py-compatible copy under this session."""
        if session.legacy_record_count >= _MAX_RECORDS:
            self._set_warning(session, "The legacy copy reached its record limit.")
            return
        record_type = str(record.get("type", "GET")).upper()
        address = record.get("connAddress")
        if isinstance(address, (list, tuple)):
            address = address[0] if address else None
        if not isinstance(address, str) or not address:
            address = self._host_of(str(record.get("url", "")))
        safe_address = self._safe_name(address, fallback="unknown")
        filename = (
            f"{datetime.now(UTC):%Y%m%d}_{record_type}_"
            f"{session.id[:8]}-{safe_address}.txt"
        )
        path = session.folder / "legacy" / filename
        try:
            serialized = json.dumps(
                record, ensure_ascii=False, sort_keys=True, indent=4, default=str
            )
            encoded_size = len(serialized.encode("utf-8")) + 2
            if session.legacy_log_bytes + encoded_size > _MAX_LOG_BYTES:
                self._set_warning(session, "The legacy copy reached its log size limit.")
                return
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8", newline="\n") as log_file:
                log_file.write(f"{serialized},\n")
            session.legacy_record_count += 1
            session.legacy_log_bytes += encoded_size
            if filename not in session.log_files:
                session.log_files.append(filename)
                session.log_files.sort()
            if time.monotonic() - session.last_summary_write >= _SUMMARY_EVERY_SECONDS:
                self._write_summary(session)
        except OSError as exc:
            self._set_warning(session, f"Could not write a legacy network log: {exc}")

    @staticmethod
    def _safe_name(value: str, *, fallback: str) -> str:
        safe = _SAFE_NAME_RE.sub("_", value).strip("._-")
        return safe[:80] or fallback

    @classmethod
    def _safe_folder_name(cls, value: str, *, fallback: str) -> str:
        """Return a path-safe folder component that is valid on Windows."""
        safe = cls._safe_name(value, fallback=fallback).lower()
        return f"_{safe}" if safe.upper() in _WINDOWS_RESERVED_NAMES else safe

    @staticmethod
    def _registrable_domain(host: str) -> str:
        labels = host.strip(".").lower().split(".")
        if len(labels) <= 2:
            return host.strip(".").lower() or "unknown"
        if labels[-2] in {"ac", "co", "com", "edu", "gov", "net", "org"} and len(
            labels[-1]
        ) == 2:
            return ".".join(labels[-3:])
        return ".".join(labels[-2:])

    def _log_filename(
        self, session: NetworkCaptureSession, record_type: str, host: str
    ) -> str:
        date = datetime.now(UTC).strftime("%Y%m%d")
        game = self._safe_name(session.game_name, fallback="unknown")
        domain = self._safe_name(host, fallback="unknown")
        return f"{date}_{record_type}_{session.id[:8]}_{domain}_{game}.txt"

    def _write_summary(self, session: NetworkCaptureSession) -> None:
        """Write an updated human-readable report beside the traffic files."""
        if session.logs_deleted:
            return
        date = session.created_at.strftime("%Y%m%d")
        filename = f"summary_{date}_{session.id[:8]}.log"
        domain = self._registrable_domain(self._host_of(session.url))
        source = "catalog" if session.game_id is not None else "CSV"
        lines = [
            "NETWORK CAPTURE SUMMARY",
            f"Provider: {session.provider_name}",
            f"Game: {session.game_name}",
            f"Source: {source}",
            f"Domain: {domain}",
            f"URL: {session.url}",
            f"Started: {session.created_at.isoformat()}",
            f"Status: {session.status}",
            "",
            "RECORD COUNTS",
            f"POST: {session.record_counts['POST']}",
            f"WS: {session.record_counts['WS']}",
            f"GET: {session.record_counts['GET']}",
            f"Total: {session.record_count}",
            "",
            "UNMATCHED TRAFFIC",
            "POST/WS: none (capture is scoped to one selected game)",
            "GET: 0",
            "",
            "FILTERED",
            f"Static resources: {session.skipped_static}",
            f"Noise hosts: {session.skipped_noise}",
            f"Capture errors: {session.tracker_errors}",
            "",
            "LOG FILES",
            *(
                [*session.log_files, filename]
                if session.log_files
                else ["(no traffic records)", filename]
            ),
        ]
        if session.warning:
            lines.extend(["", f"Warning: {session.warning}"])
        if session.error:
            lines.extend(["", f"Error: {session.error}"])
        path = session.folder / filename
        try:
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            if filename not in session.log_files:
                session.log_files.append(filename)
                session.log_files.sort()
            session.last_summary_write = time.monotonic()
        except OSError as exc:
            self._set_warning(
                session, f"Could not save the network capture summary: {exc}"
            )

    def _set_warning(
        self, session: NetworkCaptureSession, message: str
    ) -> None:
        """Retain the first non-fatal capture warning for the user."""
        if session.warning is None:
            session.warning = message
            logger.warning("Network capture %s: %s", session.id, message)

    async def _run(
        self,
        session: NetworkCaptureSession,
        worker_connection: Connection | None = None,
    ) -> None:
        """Launch one game, capture its traffic, and relay worker updates."""
        context: BrowserContext | None = None
        desktop: NetworkCaptureDesktop | None = None
        last_manifest_write = 0.0
        stop_reason = "startup_failed"
        try:
            if session.stop_event.is_set():
                session.status = "stopped"
                stop_reason = "stop_requested_before_start"
                return
            try:
                desktop = start_network_capture_desktop()
            except (OSError, RuntimeError) as exc:
                self._set_warning(
                    session,
                    "Full browser streaming is unavailable: "
                    f"{exc}. Continuing with the game preview.",
                )
            if desktop is not None:
                session.desktop_port = desktop.port
                logger.info(
                    "Network capture %s desktop display=%s vnc_port=%s",
                    session.id,
                    desktop.display,
                    desktop.port,
                )
                self._send_worker_update(session, worker_connection)
            browser = await self._ensure_browser(
                display=desktop.display if desktop is not None else None
            )
            width, height = viewport_size()
            context = await browser.new_context(
                viewport={"width": width, "height": height},
                device_scale_factor=1,
            )
            session.context = context
            context.on(
                "page",
                lambda page: self._attach_page(session, page),
            )
            page = await context.new_page()
            self._attach_page(session, page)
            session.status = "running"
            self._write_manifest(session)
            self._send_worker_update(session, worker_connection)
            try:
                await page.goto(
                    session.url,
                    wait_until="domcontentloaded",
                    timeout=_NAVIGATION_TIMEOUT_MS,
                )
            except PlaywrightTimeoutError as exc:
                raise HTTPException(
                    status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                    detail=f"Timed out while loading the game: {exc}",
                ) from exc
            stop_reason = "running"

            while not session.stop_event.is_set():
                if worker_connection is not None:
                    await self._process_worker_commands(
                        session, worker_connection
                    )
                if session.stop_event.is_set():
                    break
                if session.page is None or session.page.is_closed():
                    self._select_open_page(session)
                if session.page is None:
                    session.status = "stopped"
                    stop_reason = "no_open_browser_pages"
                    break
                idle_seconds = (
                    datetime.now(UTC) - session.last_preview_access
                ).total_seconds()
                if idle_seconds > _PREVIEW_IDLE_TIMEOUT_SECONDS:
                    session.status = "stopped"
                    stop_reason = "preview_idle_timeout"
                    break
                try:
                    session.preview_image = await session.page.screenshot(
                        type="jpeg", quality=55
                    )
                except PlaywrightError as exc:
                    self._set_warning(session, f"Preview frame failed: {exc}")
                self._send_worker_update(session, worker_connection)
                if (
                    worker_connection is not None
                    and time.monotonic() - last_manifest_write
                    >= _WORKER_MANIFEST_REFRESH_SECONDS
                ):
                    self._write_manifest(session)
                    last_manifest_write = time.monotonic()
                if worker_connection is not None:
                    await _wait_for_worker_command(worker_connection)
                else:
                    try:
                        await asyncio.wait_for(
                            session.stop_event.wait(),
                            timeout=_PREVIEW_REFRESH_SECONDS,
                        )
                    except TimeoutError:
                        continue
            if session.status == "running":
                session.status = "stopped"
            if session.stop_event.is_set():
                stop_reason = session.stop_reason or "stop_requested"
        except asyncio.CancelledError:
            session.status = "stopped"
            stop_reason = "worker_task_cancelled"
            raise
        except HTTPException as exc:
            session.status = "failed"
            session.error = str(exc.detail)
            stop_reason = f"http_error_{exc.status_code}"
        except PlaywrightError as exc:
            session.status = "failed"
            session.error = f"Browser error: {exc}"
            stop_reason = "playwright_error"
        except Exception as exc:  # noqa: BLE001 - mark unexpected worker failures.
            session.status = "failed"
            session.error = str(exc) or exc.__class__.__name__
            stop_reason = "unexpected_error"
            logger.error(
                "Network capture raised an unexpected error "
                "session_id=%s error_type=%s error=%s",
                session.id,
                exc.__class__.__name__,
                _redact_urls(session.error),
            )
        finally:
            session.finished_at = datetime.now(UTC)
            session.stop_reason = stop_reason
            pending_tasks = {
                task for task in session.response_tasks if not task.done()
            }
            if pending_tasks:
                _, unfinished = await asyncio.wait(
                    pending_tasks, timeout=5
                )
                for task in unfinished:
                    task.cancel()
                if unfinished:
                    await asyncio.gather(*unfinished, return_exceptions=True)
            if context is not None:
                try:
                    await context.close()
                except PlaywrightError as exc:
                    self._set_warning(session, f"Could not close browser context: {exc}")
            session.context = None
            session.page = None
            if desktop is not None:
                desktop.stop()
                session.desktop_port = None
            logger.log(
                logging.ERROR if session.status == "failed" else logging.INFO,
                "Network capture finished session_id=%s status=%s "
                "stop_reason=%s duration_seconds=%.2f records=%s "
                "record_counts=%s skipped_static=%s skipped_noise=%s "
                "tracker_errors=%s pending_response_tasks=%s error_type=%s "
                "error=%s warning=%s",
                session.id,
                session.status,
                stop_reason,
                (session.finished_at - session.created_at).total_seconds(),
                session.record_count,
                session.record_counts,
                session.skipped_static,
                session.skipped_noise,
                session.tracker_errors,
                len(pending_tasks),
                (
                    "HTTPException"
                    if stop_reason.startswith("http_error_")
                    else "PlaywrightError"
                    if stop_reason == "playwright_error"
                    else "UnexpectedError"
                    if stop_reason == "unexpected_error"
                    else None
                ),
                _redact_urls(session.error),
                _redact_urls(session.warning),
            )
            self._write_summary(session)
            self._write_manifest(session)
            self._send_worker_update(session, worker_connection)

    @staticmethod
    def _send_worker_update(
        session: NetworkCaptureSession,
        connection: Connection | None,
    ) -> None:
        """Send a compact live session snapshot to the API process."""
        if connection is None:
            return
        NetworkCaptureManager._send_worker_message(
            session,
            connection,
            {
                "type": "update",
                "status": session.status,
                "record_count": session.record_count,
                "record_counts": dict(session.record_counts),
                "log_files": sorted(session.log_files),
                "skipped_static": session.skipped_static,
                "skipped_noise": session.skipped_noise,
                "tracker_errors": session.tracker_errors,
                "warning": session.warning,
                "error": session.error,
                "stop_reason": session.stop_reason,
                "preview_image": session.preview_image,
                "desktop_port": session.desktop_port,
                "launch_chain": list(session.launch_chain),
                "finished_at": session.finished_at,
            },
        )

    @staticmethod
    def _send_worker_message(
        session: NetworkCaptureSession,
        connection: Connection,
        message: dict[str, Any],
    ) -> None:
        """Send a worker message and stop cleanly if the API pipe is gone."""
        try:
            connection.send(message)
        except (BrokenPipeError, EOFError, OSError, ValueError):
            session.stop_reason = "worker_api_pipe_closed"
            logger.warning(
                "Network capture could not send worker update "
                "session_id=%s reason=%s",
                session.id,
                session.stop_reason,
            )
            session.stop_event.set()

    async def _process_worker_commands(
        self,
        session: NetworkCaptureSession,
        connection: Connection,
    ) -> None:
        """Handle stop, activity, and input commands sent by the API process."""
        while connection.poll():
            try:
                message = connection.recv()
            except (EOFError, OSError, ValueError):
                session.stop_reason = "worker_command_pipe_closed"
                logger.warning(
                    "Network capture command pipe closed session_id=%s",
                    session.id,
                )
                session.stop_event.set()
                return
            if message["type"] == "stop":
                session.stop_reason = "stop_requested"
                logger.info(
                    "Network capture stop command received session_id=%s",
                    session.id,
                )
                session.stop_event.set()
            elif message["type"] == "touch":
                session.last_preview_access = datetime.now(UTC)
            elif message["type"] == "input":
                try:
                    user_input = ScreenshotCaptureInput.model_validate(
                        message["payload"]
                    )
                    await self._apply_input(session, user_input)
                except HTTPException as exc:
                    self._send_worker_message(
                        session,
                        connection,
                        {
                            "type": "input_result",
                            "id": message["id"],
                            "status_code": exc.status_code,
                            "error": exc.detail,
                        },
                    )
                except PlaywrightError as exc:
                    self._send_worker_message(
                        session,
                        connection,
                        {
                            "type": "input_result",
                            "id": message["id"],
                            "status_code": status.HTTP_502_BAD_GATEWAY,
                            "error": f"Could not forward input to the game: {exc}",
                        },
                    )
                else:
                    self._send_worker_message(
                        session,
                        connection,
                        {
                            "type": "input_result",
                            "id": message["id"],
                            "status_code": status.HTTP_204_NO_CONTENT,
                            "error": None,
                        },
                    )

    def _write_manifest(self, session: NetworkCaptureSession) -> None:
        """Persist the session summary beside its traffic log."""
        self._session_folders[session.id] = session.folder
        data = {
            "id": session.id,
            "game_id": session.game_id,
            "provider_name": session.provider_name,
            "game_name": session.game_name,
            "url": session.url,
            "status": session.status,
            "record_count": session.record_count,
            "record_counts": dict(session.record_counts),
            "skipped_static": session.skipped_static,
            "skipped_noise": session.skipped_noise,
            "tracker_errors": session.tracker_errors,
            "error": session.error,
            "warning": session.warning,
            "log_filename": session.log_filename,
            "log_files": sorted(session.log_files),
            "logs_deleted": session.logs_deleted,
            "preview_available": session.preview_available,
            "desktop_available": session.desktop_available,
            "created_at": session.created_at.isoformat(),
            "finished_at": (
                session.finished_at.isoformat()
                if session.finished_at is not None
                else None
            ),
            "launch_chain": list(session.launch_chain),
        }
        temporary_path = session.folder / "session.json.tmp"
        try:
            temporary_path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            temporary_path.replace(session.folder / "session.json")
        except OSError as exc:
            self._set_warning(session, f"Could not save session details: {exc}")

    def _find_session_folder(self, session_id: str) -> Path:
        """Locate a session manifest in the hierarchical log directory."""
        if not _SESSION_ID_RE.fullmatch(session_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Network capture session not found",
            )
        folder = self._session_folders.get(session_id)
        if folder is not None and (folder / "session.json").is_file():
            return folder
        self._session_folders.pop(session_id, None)
        try:
            for manifest_path in NETWORK_LOG_DIR.rglob("session.json"):
                if manifest_path.parent.name == session_id:
                    self._session_folders[session_id] = manifest_path.parent
                    return manifest_path.parent
        except OSError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Could not locate network capture files: {exc}",
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Network capture session not found",
        )

    def _read_manifest(self, session_id: str) -> dict[str, Any]:
        """Read a persisted session summary after validating its identifier."""
        folder = self._find_session_folder(session_id)
        manifest_path = folder / "session.json"
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Network capture session not found",
            ) from exc
        except (OSError, json.JSONDecodeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Could not read the network capture session: {exc}",
            ) from exc
        data["log_files"] = self._list_log_files(folder)
        data.setdefault("provider_name", "Unknown Provider")
        data["logs_deleted"] = bool(data.get("logs_deleted", False))
        data.setdefault("desktop_available", False)
        if (
            session_id not in self._sessions
            and data.get("status") in {"starting", "running"}
        ):
            data["status"] = "failed"
            data["error"] = "The API restarted before this capture finished."
            data["preview_available"] = False
            data["desktop_available"] = False
            data["finished_at"] = datetime.now(UTC).isoformat()
            temporary_path = manifest_path.with_suffix(".json.tmp")
            try:
                temporary_path.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                temporary_path.replace(manifest_path)
            except OSError as exc:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Could not recover the network capture summary: {exc}",
                ) from exc
        return data

    def list_sessions(self) -> list[NetworkCaptureSession | dict[str, Any]]:
        """Return persisted session summaries, newest first."""
        sessions: dict[str, NetworkCaptureSession | dict[str, Any]] = {}
        for manifest_path in NETWORK_LOG_DIR.rglob("session.json"):
            session_id = manifest_path.parent.name
            if not _SESSION_ID_RE.fullmatch(session_id):
                continue
            self._session_folders[session_id] = manifest_path.parent
            try:
                sessions[session_id] = self._read_manifest(session_id)
            except HTTPException:
                logger.warning(
                    "Skipping unreadable network capture in %s",
                    manifest_path.parent,
                )
        sessions.update(self._sessions)
        return sorted(
            sessions.values(),
            key=lambda item: (
                item.created_at
                if isinstance(item, NetworkCaptureSession)
                else datetime.fromisoformat(item["created_at"])
            ),
            reverse=True,
        )

    def get_session(
        self, session_id: str
    ) -> NetworkCaptureSession | dict[str, Any]:
        """Return an active or persisted network capture summary."""
        session = self._sessions.get(session_id)
        if session is not None:
            if session.status in {"starting", "running"}:
                session.last_preview_access = datetime.now(UTC)
                worker = self._workers.get(session_id)
                if worker is None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="The game worker is not available.",
                    )
                try:
                    self._send_worker_command(worker, {"type": "touch"})
                except (BrokenPipeError, EOFError, OSError, ValueError) as exc:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="The game worker is not available.",
                    ) from exc
            return session
        return self._read_manifest(session_id)

    @staticmethod
    def _list_log_files(folder: Path) -> list[str]:
        """List only downloadable text and summary file names for a session."""
        return sorted(
            path.name
            for path in folder.rglob("*")
            if path.is_file() and path.suffix in {".txt", ".log"}
        )

    def get_live_session(self, session_id: str) -> NetworkCaptureSession:
        """Return an active session that can accept input or preview requests."""
        session = self._sessions.get(session_id)
        if session is None or session.status not in {"starting", "running"}:
            self._read_manifest(session_id)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The network capture browser is no longer active.",
            )
        session.last_preview_access = datetime.now(UTC)
        worker = self._workers.get(session_id)
        if worker is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The game worker is not available.",
            )
        try:
            self._send_worker_command(worker, {"type": "touch"})
        except (BrokenPipeError, EOFError, OSError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The game worker is not available.",
            ) from exc
        return session

    def get_preview_session(
        self, session_id: str
    ) -> NetworkCaptureSession | None:
        """Return a live preview session, or ``None`` after it has stopped."""
        session = self._sessions.get(session_id)
        if session is None:
            manifest = self._read_manifest(session_id)
            if manifest.get("status") not in {"starting", "running"}:
                return None
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The game worker is not available.",
            )
        if session.status not in {"starting", "running"}:
            return None
        return self.get_live_session(session_id)

    def create_archive(self, session_id: str) -> Path:
        """Create a temporary ZIP of one session's server-side log files."""
        manifest = self._read_manifest(session_id)
        session = self._sessions.get(session_id)
        if (
            session is not None
            and session.status not in {"starting", "running"}
            and not session.logs_deleted
        ):
            self._write_summary(session)
            self._write_manifest(session)
        folder = self._session_folders[session_id]
        archive_path: Path | None = None
        provider_folder = self._safe_folder_name(
            session.provider_name
            if session is not None
            else str(manifest.get("provider_name") or ""),
            fallback="unknown_provider",
        )
        game_folder = self._safe_folder_name(
            session.game_name
            if session is not None
            else str(manifest.get("game_name") or ""),
            fallback="unknown_game",
        )
        try:
            with NamedTemporaryFile(
                prefix=f"network_capture_{session_id}_",
                suffix=".zip",
                delete=False,
            ) as archive_file:
                archive_path = Path(archive_file.name)
            with zipfile.ZipFile(
                archive_path, mode="w", compression=zipfile.ZIP_DEFLATED
            ) as archive:
                for path in sorted(folder.rglob("*")):
                    if path.is_file():
                        archive.write(
                            path,
                            arcname=(
                                f"{provider_folder}/{game_folder}/"
                                f"{path.relative_to(folder).as_posix()}"
                            ),
                        )
        except (OSError, zipfile.BadZipFile) as exc:
            if archive_path is not None:
                self.remove_archive(archive_path)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Could not create the network capture archive: {exc}",
            ) from exc
        return archive_path

    def archive_filename(self, session_id: str) -> str:
        """Build a safe ZIP filename from the game name and session start time."""
        session = self._sessions.get(session_id)
        if session is not None:
            game_name = session.game_name
            created_at = session.created_at
        else:
            manifest = self._read_manifest(session_id)
            game_name = manifest.get("game_name")
            created_at_value = manifest.get("created_at")
            try:
                created_at = datetime.fromisoformat(created_at_value)
            except (TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Could not determine the capture session date.",
                ) from exc

        if not isinstance(game_name, str) or not game_name.strip():
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Could not determine the capture game name.",
            )
        safe_game_name = self._safe_name(game_name, fallback="game").lower()
        timestamp = created_at.astimezone(UTC).strftime(
            "%Y-%m-%d_%H-%M-%S_UTC"
        )
        return f"{safe_game_name}_{timestamp}.zip"

    @staticmethod
    def remove_archive(path: Path) -> None:
        """Remove a temporary archive after the HTTP response is sent."""
        try:
            path.unlink()
        except FileNotFoundError:
            return
        except OSError:
            logger.warning("Could not remove temporary archive %s", path)

    async def delete_log_files(
        self, session_ids: list[str]
    ) -> list[NetworkCaptureSession | dict[str, Any]]:
        """Stop selected active captures and remove only their log files.

        Session manifests are retained so capture history and record counts
        remain available after the traffic files and summaries are removed.
        """
        unique_ids = list(dict.fromkeys(session_ids))
        folders: dict[str, Path] = {}
        for session_id in unique_ids:
            folder = self._find_session_folder(session_id)
            if session_id not in self._sessions:
                self._read_manifest(session_id)
            folders[session_id] = folder

        for session_id in unique_ids:
            session = self._sessions.get(session_id)
            if session is not None and session.status in {"starting", "running"}:
                await self.stop_session(session_id)

        for session_id in unique_ids:
            folder = folders[session_id]
            try:
                for path in folder.rglob("*"):
                    if path.is_file() and path.suffix in {".txt", ".log"}:
                        path.unlink()
            except OSError as exc:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=(
                        f"Could not delete log files for session "
                        f"{session_id}: {exc}"
                    ),
                ) from exc

            manifest_path = folder / "session.json"
            try:
                manifest = json.loads(
                    manifest_path.read_text(encoding="utf-8")
                )
                manifest["log_files"] = []
                manifest["logs_deleted"] = True
                temporary_path = folder / "session.json.tmp"
                temporary_path.write_text(
                    json.dumps(manifest, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                temporary_path.replace(manifest_path)
            except (OSError, json.JSONDecodeError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=(
                        f"Could not update session {session_id} after "
                        f"deleting its logs: {exc}"
                    ),
                ) from exc

            session = self._sessions.get(session_id)
            if session is not None:
                session.log_files = []
                session.logs_deleted = True

        return [self.get_session(session_id) for session_id in unique_ids]

    async def delete_sessions(self, session_ids: list[str]) -> None:
        """Stop selected active captures and permanently remove their history."""
        unique_ids = list(dict.fromkeys(session_ids))
        folders: dict[str, Path] = {}
        root = NETWORK_LOG_DIR.resolve()
        for session_id in unique_ids:
            folder = self._find_session_folder(session_id)
            if not folder.resolve().is_relative_to(root):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Network capture session is outside the log directory.",
                )
            if session_id not in self._sessions:
                self._read_manifest(session_id)
            folders[session_id] = folder

        for session_id in unique_ids:
            session = self._sessions.get(session_id)
            if session is not None and session.status in {"starting", "running"}:
                await self.stop_session(session_id)

        for session_id in unique_ids:
            try:
                shutil.rmtree(folders[session_id])
            except OSError as exc:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=(
                        f"Could not permanently delete session "
                        f"{session_id}: {exc}"
                    ),
                ) from exc
            self._sessions.pop(session_id, None)
            self._session_folders.pop(session_id, None)
            self._workers.pop(session_id, None)

    async def send_input(
        self, session_id: str, user_input: ScreenshotCaptureInput
    ) -> None:
        """Forward normalized pointer and keyboard input to the live game."""
        self.get_live_session(session_id)
        worker = self._workers.get(session_id)
        if worker is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The game worker is not available for input.",
            )
        command_id = uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        worker.pending_inputs[command_id] = future
        try:
            self._send_worker_command(
                worker,
                {
                    "type": "input",
                    "id": command_id,
                    "payload": user_input.model_dump(),
                },
            )
        except (BrokenPipeError, EOFError, OSError, ValueError) as exc:
            worker.pending_inputs.pop(command_id, None)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The game worker is not available for input.",
            ) from exc
        try:
            await asyncio.wait_for(future, timeout=10)
        except TimeoutError as exc:
            worker.pending_inputs.pop(command_id, None)
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="The game worker did not respond to input.",
            ) from exc

    async def _apply_input(
        self,
        session: NetworkCaptureSession,
        user_input: ScreenshotCaptureInput,
    ) -> None:
        """Apply validated input inside the game worker."""
        page = session.page
        if page is None or page.is_closed():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The game preview is not available for input.",
            )
        if user_input.action == "click":
            if user_input.x is None or user_input.y is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Click input requires normalized x and y.",
                )
            width, height = viewport_size()
            await page.mouse.click(
                min(width - 1, round(user_input.x * width)),
                min(height - 1, round(user_input.y * height)),
            )
        elif user_input.action == "scroll":
            if user_input.x is None or user_input.y is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Scroll input requires normalized x and y.",
                )
            width, height = viewport_size()
            await page.mouse.move(
                min(width - 1, round(user_input.x * width)),
                min(height - 1, round(user_input.y * height)),
            )
            await page.mouse.wheel(user_input.delta_x, user_input.delta_y)
        elif user_input.action == "type":
            if user_input.text is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Text input requires text.",
                )
            await page.keyboard.type(user_input.text)
        else:
            if user_input.key is None or user_input.key not in _ALLOWED_KEYS:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="That keyboard key is not supported.",
                )
            await page.keyboard.press(user_input.key)

    async def stop_session(self, session_id: str) -> None:
        """Stop an active game worker and wait for its logs to be finalized."""
        session = self._sessions.get(session_id)
        if session is None or session.status not in {"starting", "running"}:
            self._read_manifest(session_id)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The network capture session is not active.",
            )
        worker = self._workers.get(session_id)
        if worker is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The game worker is not available.",
            )
        try:
            self._send_worker_command(worker, {"type": "stop"})
        except (BrokenPipeError, EOFError, OSError, ValueError) as exc:
            logger.exception(
                "Could not send stop command to network capture worker "
                "session_id=%s",
                session_id,
            )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The game worker is not available.",
            ) from exc
        logger.info(
            "Network capture stop requested session_id=%s status=%s "
            "records=%s record_counts=%s",
            session.id,
            session.status,
            session.record_count,
            session.record_counts,
        )
        if session.task is not None:
            await session.task

    async def shutdown(self) -> None:
        """Stop worker processes and wait for their browsers to close."""
        for worker in list(self._workers.values()):
            try:
                self._send_worker_command(worker, {"type": "stop"})
            except (BrokenPipeError, EOFError, OSError, ValueError):
                logger.warning(
                    "Could not send shutdown to capture worker %s",
                    worker.process.name,
                )
        tasks = [
            session.task
            for session in self._sessions.values()
            if session.task is not None
        ]
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=15)
            if pending:
                logger.warning("Terminating capture workers after shutdown timeout")
                for worker in list(self._workers.values()):
                    if worker.process.is_alive():
                        worker.process.terminate()
                await asyncio.gather(*pending, return_exceptions=True)
        if self._browser is not None:
            try:
                await self._browser.close()
            except PlaywrightError as exc:
                logger.warning("Could not close network capture browser: %s", exc)
            finally:
                self._browser = None
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except PlaywrightError as exc:
                logger.warning("Could not stop Playwright driver: %s", exc)
            finally:
                self._playwright = None

    def _prune(self) -> None:
        """Drop the oldest in-memory sessions while retaining their disk logs."""
        if len(self._sessions) <= _MAX_SESSIONS:
            return
        completed = sorted(
            (
                session
                for session in self._sessions.values()
                if session.status not in {"starting", "running"}
            ),
            key=lambda item: item.created_at,
        )
        for session in completed[: len(self._sessions) - _MAX_SESSIONS]:
            self._sessions.pop(session.id, None)


def _network_capture_worker(
    session_id: str,
    game_id: int | None,
    game_name: str,
    url: str,
    folder: str,
    created_at: str,
    connection: Connection,
) -> None:
    """Run one game's browser and traffic capture in its own Python process."""
    worker_manager = NetworkCaptureManager()
    session = NetworkCaptureSession(
        id=session_id,
        game_id=game_id,
        game_name=game_name,
        url=url,
        folder=Path(folder),
        created_at=datetime.fromisoformat(created_at),
    )

    async def run_worker() -> None:
        try:
            await worker_manager._run(session, worker_connection=connection)
        finally:
            await worker_manager.shutdown()

    try:
        asyncio.run(run_worker())
    finally:
        connection.close()


manager = NetworkCaptureManager()
