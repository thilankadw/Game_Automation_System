"""Server-side extraction of text from selector-configured web pages."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import multiprocessing
import os
import queue
import re
import socket
import threading
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from multiprocessing.connection import Connection
from multiprocessing.process import BaseProcess
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import HTTPException, status
from playwright.async_api import Browser, Page, Route, async_playwright
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from app.schemas.game_catalog import (
    DEFAULT_GAME_ITEM,
    DEFAULT_GAMES_CONTAINER,
    DEFAULT_TITLE_SELECTOR,
    DEFAULT_URL,
)
from app.services.browser import (
    DESKTOP_LAUNCH_ARGS,
    LAUNCH_ARGS,
    headless,
    viewport_size,
)
from app.services.local_window import chrome_windows, find_new_chrome_window
from app.services.network_capture_desktop import (
    NetworkCaptureDesktop,
    start_network_capture_desktop,
)

logger = logging.getLogger(__name__)

SCROLL_PIXELS = 900
SCROLL_WAIT_MS = 300
NEW_GAMES_TIMEOUT_MS = 6_000
# After this many scroll rounds without new items, slow down and keep
# watching for lazily loaded items until the operator presses Stop.
STABLE_LIMIT = 2
IDLE_POLL_MS = 3_000
CONTAINER_POLL_MS = 2_000
# With automatic scrolling off, re-read the page this often for values the
# operator reveals by scrolling the live browser view themselves.
MANUAL_POLL_MS = 1_000
NEW_ITEMS_AFTER_CLICK_MS = 2_500
STOP_GRACE_SECONDS = 30
# Same ceiling as network capture: each run is its own process and browser.
_MAX_EXTRACTIONS_CEILING = 50


def _max_active_extractions() -> int:
    """Parallel-run limit; ``MAX_ACTIVE_EXTRACTIONS`` lowers it on small hosts.

    Each run is a full Chrome (0.5-1.5 GB with software rendering), so a
    server that cannot hold 50 should cap runs instead of having the kernel
    kill Chrome mid-run.
    """
    raw = os.getenv("MAX_ACTIVE_EXTRACTIONS", "").strip()
    try:
        value = int(raw) if raw else _MAX_EXTRACTIONS_CEILING
    except ValueError:
        value = _MAX_EXTRACTIONS_CEILING
    return max(1, min(value, _MAX_EXTRACTIONS_CEILING))


MAX_ACTIVE_EXTRACTIONS = _max_active_extractions()
# Resource types extraction never needs; skipping them saves memory.
_SKIPPED_RESOURCE_TYPES = frozenset({"image", "media", "font"})
MAX_STORED_EXTRACTIONS = 200
WORKER_UPDATE_SECONDS = 1.0
# Clicks a visible "More games" / "Show more" / "Load more" style button.
# Many catalogs only load the next page on click (or only switch to infinite
# scroll after the first click). Links are only clicked when they do not
# navigate away, so the run stays on the configured page.
LOAD_MORE_SCRIPT = r"""({containerSelector, buttonSelector, scrollIntoView}) => {
    const usable = (element) => {
        if (element.disabled || element.getAttribute("aria-disabled") === "true") {
            return false;
        }
        const box = element.getBoundingClientRect();
        return box.width > 0 && box.height > 0;
    };
    const press = (button) => {
        const label = (button.innerText || button.textContent || "").trim()
            || button.getAttribute("aria-label") || buttonSelector || "button";
        if (scrollIntoView) {
            button.scrollIntoView({ block: "center" });
        }
        button.click();
        return label;
    };
    // The operator's own selector wins: click the first usable match.
    if (buttonSelector) {
        let matches;
        try {
            matches = [...document.querySelectorAll(buttonSelector)];
        } catch (error) {
            return null;
        }
        const button = matches.find(usable);
        return button ? press(button) : null;
    }
    // Only consider buttons that come after the item list, so sidebar or
    // menu toggles ("Show more" categories) are never clicked.
    const containers = [...document.querySelectorAll(containerSelector)];
    const anchor = containers[containers.length - 1];
    if (!anchor) {
        return null;
    }
    const pattern = /^(load|show|view|see|display)\s+(more|all)\b|^more(\s+(games|results|items|slots))?$/i;
    const candidates = [
        ...document.querySelectorAll('button, [role="button"], a')
    ].filter((element) => {
        if (anchor.contains(element)) {
            return false;
        }
        if (!(anchor.compareDocumentPosition(element) & Node.DOCUMENT_POSITION_FOLLOWING)) {
            return false;
        }
        const text = (element.innerText || element.textContent || "").trim();
        if (!text || text.length > 40 || !pattern.test(text)) {
            return false;
        }
        if (element.tagName === "A") {
            const href = element.getAttribute("href");
            if (href && href !== "#" && !href.startsWith("javascript:")) {
                return false;
            }
        }
        return usable(element);
    });
    if (candidates.length === 0) {
        return null;
    }
    // Document order: the first match after the list is its own button.
    return press(candidates[0]);
}"""
COLLECT_TITLES_SCRIPT = """({containerSelector, itemSelector, titleSelector}) => {
    const values = [];
    for (const container of document.querySelectorAll(containerSelector)) {
        for (const item of container.querySelectorAll(itemSelector)) {
            // The text selector may match the item itself, e.g. an <a> item
            // with "a[aria-label]", or one of its descendants.
            const title = item.matches(titleSelector)
                ? item
                : item.querySelector(titleSelector);
            if (!title) {
                continue;
            }
            // Fall back to accessible names for image-only cards.
            const text = (
                (title.textContent || "").trim() ||
                (title.getAttribute("aria-label") || "").trim() ||
                (title.getAttribute("title") || "").trim() ||
                (title.getAttribute("alt") || "").trim()
            );
            if (text) {
                values.push(text);
            }
        }
    }
    return values;
}"""
SCROLL_STEP_SCRIPT = """({containerSelector, scrollPixels}) => {
    const containers = [...document.querySelectorAll(containerSelector)];
    if (containers.length === 0) {
        return { moved: false, target: "missing" };
    }

    let target = null;
    for (let node = containers[0]; node; node = node.parentElement) {
        if (node === document.body || node === document.documentElement) {
            break;
        }
        const style = window.getComputedStyle(node);
        if (
            /(auto|scroll|hidden)/.test(style.overflowY) &&
            node.scrollHeight > node.clientHeight + 1
        ) {
            target = node;
            break;
        }
    }

    const isDocument = target === null;
    const viewportHeight = isDocument ? window.innerHeight : target.clientHeight;
    const top = () => isDocument
        ? window.scrollY
        : target.scrollTop;
    const maxTop = () => isDocument
        ? document.scrollingElement.scrollHeight - window.innerHeight
        : target.scrollHeight - target.clientHeight;
    const setTop = (value) => {
        if (isDocument) {
            window.scrollTo({ top: value, behavior: "instant" });
        } else {
            target.scrollTop = value;
        }
    };

    const currentTop = top();
    const maximum = Math.max(0, maxTop());
    const step = Math.max(300, Math.min(scrollPixels, viewportHeight * 0.8));
    if (currentTop >= maximum - 150) {
        setTop(Math.max(0, maximum - Math.max(200, viewportHeight * 0.25)));
    } else {
        setTop(Math.min(maximum, currentTop + step));
    }

    return {
        moved: top() !== currentTop,
        target: isDocument ? "document" : "element"
    };
}"""
SCROLL_METRICS_SCRIPT = """({containerSelector, itemSelector}) => {
    const containers = [...document.querySelectorAll(containerSelector)];
    if (containers.length === 0) {
        return { atBottom: false, target: "missing" };
    }

    let target = null;
    for (let node = containers[0]; node; node = node.parentElement) {
        if (node === document.body || node === document.documentElement) {
            break;
        }
        const style = window.getComputedStyle(node);
        if (
            /(auto|scroll|hidden)/.test(style.overflowY) &&
            node.scrollHeight > node.clientHeight + 1
        ) {
            target = node;
            break;
        }
    }

    const isDocument = target === null;
    const top = isDocument ? window.scrollY : target.scrollTop;
    const maximum = isDocument
        ? document.scrollingElement.scrollHeight - window.innerHeight
        : target.scrollHeight - target.clientHeight;
    return {
        atBottom: top >= maximum - 150,
        target: isDocument ? "document" : "element"
    };
}"""

CatalogScrapeStatus = Literal[
    "starting",
    "running",
    "completed",
    "failed",
    "cancelled",
]


@dataclass
class GameCatalogScrapeSession:
    """An extraction job running in a browser on the API host."""

    id: str
    url: str = DEFAULT_URL
    games_container: str = DEFAULT_GAMES_CONTAINER
    game_item: str = DEFAULT_GAME_ITEM
    title_selector: str = DEFAULT_TITLE_SELECTOR
    status: CatalogScrapeStatus = "starting"
    loaded_games: int = 0
    titles: list[str] = field(default_factory=list)
    error: str | None = None
    # Non-fatal note for the operator while a run is active.
    warning: str | None = None
    # Informational note, e.g. the container selector was adjusted.
    notice: str | None = None
    # When off, the run only collects values; the operator scrolls the live
    # browser view. Toggled at any time while the run is active.
    auto_scroll: bool = True
    # Click a "Load more" button when the list stops growing. Uses
    # ``load_more_selector`` when set, otherwise recognizes common labels.
    load_more: bool = True
    load_more_selector: str | None = None
    # How the run's browser went away, if it did: "page_closed",
    # "page_crashed", or "browser_exited". Used to explain the failure.
    browser_lost: str | None = field(default=None, repr=False)
    # Wheel scrolls from the live view, as (fx, fy, delta_x, delta_y) with fx
    # and fy in 0-1 over the page; replayed inside the page by the run.
    wheel_events: queue.SimpleQueue[tuple[float, float, float, float]] = field(
        default_factory=queue.SimpleQueue, repr=False
    )
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None
    desktop_port: int | None = field(default=None, repr=False)
    window_handle: int | None = field(default=None, repr=False)
    # Set by Stop. A threading.Event because, inside a worker process, the
    # pipe listener that receives Stop runs on its own thread.
    stop_requested: threading.Event = field(
        default_factory=threading.Event, repr=False
    )
    task: asyncio.Task[None] | None = field(default=None, repr=False)

    @property
    def desktop_available(self) -> bool:
        """Return whether the live browser desktop can be streamed."""
        return self.status in {"starting", "running"} and (
            self.desktop_port is not None
        )

    @property
    def value_count(self) -> int:
        """Return how many values have been extracted so far."""
        return len(self.titles)

    @property
    def window_available(self) -> bool:
        """Return whether a local Chrome window can be mirrored (Windows)."""
        return self.status in {"starting", "running"} and (
            self.window_handle is not None
        )


@dataclass
class _ExtractionWorker:
    """Parent-process handle for one extraction's worker process."""

    process: BaseProcess
    connection: Connection
    send_lock: threading.Lock = field(default_factory=threading.Lock)


class GameCatalogScrapeManager:
    """Run web extractions in parallel, one isolated worker process each.

    Mirrors network capture: every extraction gets its own spawned Python
    process with its own Playwright driver, Chrome, and (on Linux) private
    desktop, so up to :data:`MAX_ACTIVE_EXTRACTIONS` runs cannot block or
    crash each other or the API's event loop. Workers stream progress and
    newly found values back over a pipe.
    """

    def __init__(self, *, use_worker_processes: bool = True) -> None:
        """Create a manager.

        Args:
            use_worker_processes: Run each extraction in its own process.
                ``False`` runs them as tasks on the current event loop, which
                is what the worker process itself and the tests use.
        """
        self._sessions: dict[str, GameCatalogScrapeSession] = {}
        self._workers: dict[str, _ExtractionWorker] = {}
        self._use_worker_processes = use_worker_processes

    def start(
        self,
        url: str = DEFAULT_URL,
        games_container: str = DEFAULT_GAMES_CONTAINER,
        game_item: str = DEFAULT_GAME_ITEM,
        title_selector: str = DEFAULT_TITLE_SELECTOR,
        auto_scroll: bool = True,
        load_more: bool = True,
        load_more_selector: str | None = None,
    ) -> GameCatalogScrapeSession:
        """Start an extraction alongside any that are already running.

        Args:
            auto_scroll: Scroll the page automatically to load more items.
                Can be changed later with :meth:`set_options`.
            load_more: Click a "Load more" button when the list stops
                growing. Can be changed later with :meth:`set_options`.
            load_more_selector: CSS selector of that button; ``None``
                recognizes common "Load more" / "Show more" labels.

        Returns:
            The newly created extraction session.

        Raises:
            HTTPException: 409 when :data:`MAX_ACTIVE_EXTRACTIONS` runs are
                already active, or 503 when the worker cannot be started.
        """
        active = sum(
            session.status in {"starting", "running"}
            for session in self._sessions.values()
        )
        if active >= MAX_ACTIVE_EXTRACTIONS:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"At most {MAX_ACTIVE_EXTRACTIONS} web extractions can "
                    "run at once on this server. Stop one, or raise "
                    "MAX_ACTIVE_EXTRACTIONS if the server has memory to spare."
                ),
            )

        session = GameCatalogScrapeSession(
            id=uuid.uuid4().hex,
            url=url,
            games_container=games_container,
            game_item=game_item,
            title_selector=title_selector,
            auto_scroll=auto_scroll,
            load_more=load_more,
            load_more_selector=load_more_selector,
        )
        self._sessions[session.id] = session
        self._prune_sessions()
        if not self._use_worker_processes:
            session.task = asyncio.create_task(self._run(session))
            return session
        try:
            self._start_worker(session)
        except (OSError, RuntimeError, ValueError) as exc:
            session.status = "failed"
            session.error = f"Could not start the extraction worker: {exc}"
            session.finished_at = datetime.now(UTC)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=session.error,
            ) from exc
        return session

    def list_sessions(self) -> list[GameCatalogScrapeSession]:
        """Return every stored extraction, newest first."""
        return sorted(
            self._sessions.values(),
            key=lambda session: session.created_at,
            reverse=True,
        )

    def get_live_desktop_port(self, session_id: str) -> int | None:
        """Return the VNC port of a running extraction's desktop, if any."""
        session = self._sessions.get(session_id)
        if session is None or not session.desktop_available:
            return None
        return session.desktop_port

    def get_live_window_handle(self, session_id: str) -> int | None:
        """Return the local Chrome window of a running extraction, if any."""
        session = self._sessions.get(session_id)
        if session is None or not session.window_available:
            return None
        return session.window_handle

    def get(self, session_id: str) -> GameCatalogScrapeSession:
        """Return an extraction session by ID.

        Args:
            session_id: Session ID returned by :meth:`start`.

        Raises:
            HTTPException: If the session does not exist.
        """
        session = self._sessions.get(session_id)
        if session is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Web extraction session not found.",
            )
        return session

    def set_auto_scroll(
        self, session_id: str, enabled: bool
    ) -> GameCatalogScrapeSession:
        """Turn automatic scrolling on or off for an active extraction."""
        return self.set_options(session_id, auto_scroll=enabled)

    def set_options(
        self,
        session_id: str,
        *,
        auto_scroll: bool | None = None,
        load_more: bool | None = None,
    ) -> GameCatalogScrapeSession:
        """Change automatic scrolling or "Load more" clicks while a run is active.

        Args:
            session_id: Session ID returned by :meth:`start`.
            auto_scroll: ``True`` to scroll automatically, ``False`` to only
                collect values while the operator scrolls the live view.
            load_more: Whether to click the "Load more" button.

        Raises:
            HTTPException: 404 for an unknown run, 409 when it is not active.
        """
        session = self.get(session_id)
        if session.status not in {"starting", "running"}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The web extraction is not running.",
            )
        if auto_scroll is not None:
            session.auto_scroll = auto_scroll
        if load_more is not None:
            session.load_more = load_more
        worker = self._workers.get(session_id)
        if worker is not None:
            try:
                with worker.send_lock:
                    worker.connection.send(
                        {
                            "type": "options",
                            "auto_scroll": session.auto_scroll,
                            "load_more": session.load_more,
                        }
                    )
            except (BrokenPipeError, EOFError, OSError, ValueError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="The extraction worker is no longer available.",
                ) from exc
        logger.info(
            "Web extraction %s options: auto_scroll=%s load_more=%s",
            session_id,
            session.auto_scroll,
            session.load_more,
        )
        return session

    def scroll_page(
        self,
        session_id: str,
        fx: float,
        fy: float,
        delta_x: float,
        delta_y: float,
    ) -> bool:
        """Scroll a running extraction's page at a point, as a mouse wheel.

        Args:
            session_id: Session ID returned by :meth:`start`.
            fx: Horizontal position over the page, 0-1.
            fy: Vertical position over the page, 0-1.
            delta_x: Horizontal wheel delta in pixels.
            delta_y: Vertical wheel delta in pixels.

        Returns:
            ``False`` when the run is not active or its worker is gone.
        """
        session = self._sessions.get(session_id)
        if session is None or session.status not in {"starting", "running"}:
            return False
        event = (fx, fy, delta_x, delta_y)
        worker = self._workers.get(session_id)
        if worker is None:
            session.wheel_events.put(event)
            return True
        try:
            with worker.send_lock:
                worker.connection.send({"type": "wheel", "event": event})
        except (BrokenPipeError, EOFError, OSError, ValueError):
            return False
        return True

    async def stop(self, session_id: str) -> None:
        """Finish an active extraction and keep the values found so far.

        The extraction loop sees the stop request, returns what it collected,
        and closes its browser, so the run ends as ``completed``. If it does
        not finish within :data:`STOP_GRACE_SECONDS` (for example while a slow
        page is still loading), it is cancelled or its worker terminated.

        Args:
            session_id: Session ID returned by :meth:`start`.
        """
        session = self.get(session_id)
        if session.task is None or session.task.done():
            return
        session.stop_requested.set()
        worker = self._workers.get(session_id)
        if worker is not None:
            self._send_stop(worker)
        try:
            await asyncio.wait_for(
                asyncio.shield(session.task), timeout=STOP_GRACE_SECONDS
            )
        except TimeoutError:
            if worker is not None and worker.process.is_alive():
                worker.process.terminate()
            else:
                session.task.cancel()
            try:
                await session.task
            except asyncio.CancelledError:
                pass
        except asyncio.CancelledError:
            # Only swallow the run's own cancellation, never our caller's.
            if not session.task.cancelled():
                raise
        if session.status in {"starting", "running"}:
            session.status = "cancelled"
            session.finished_at = datetime.now(UTC)

    async def shutdown(self) -> None:
        """Stop every extraction before the API shuts down."""
        for worker in list(self._workers.values()):
            self._send_stop(worker)
        tasks = [
            session.task
            for session in self._sessions.values()
            if session.task is not None and not session.task.done()
        ]
        for session in self._sessions.values():
            session.stop_requested.set()
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=STOP_GRACE_SECONDS)
        for worker in list(self._workers.values()):
            if worker.process.is_alive():
                worker.process.terminate()
        for task in pending:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _prune_sessions(self) -> None:
        """Keep finished session history bounded; never drop active runs."""
        if len(self._sessions) <= MAX_STORED_EXTRACTIONS:
            return
        finished = sorted(
            (
                session
                for session in self._sessions.values()
                if session.status not in {"starting", "running"}
            ),
            key=lambda session: session.created_at,
        )
        for session in finished[: len(self._sessions) - MAX_STORED_EXTRACTIONS]:
            del self._sessions[session.id]

    def _start_worker(self, session: GameCatalogScrapeSession) -> None:
        """Spawn an isolated worker process for one extraction."""
        process_context = multiprocessing.get_context("spawn")
        parent_connection, child_connection = process_context.Pipe(duplex=True)
        process = process_context.Process(
            target=_extraction_worker,
            args=(
                session.id,
                session.url,
                session.games_container,
                session.game_item,
                session.title_selector,
                session.auto_scroll,
                child_connection,
                session.load_more,
                session.load_more_selector,
            ),
            name=f"web-extraction-{session.id[:8]}",
        )
        try:
            process.start()
        except (OSError, RuntimeError, ValueError):
            parent_connection.close()
            child_connection.close()
            raise
        child_connection.close()
        worker = _ExtractionWorker(process=process, connection=parent_connection)
        self._workers[session.id] = worker
        session.task = asyncio.create_task(self._monitor_worker(session, worker))

    @staticmethod
    def _send_stop(worker: _ExtractionWorker) -> None:
        """Ask a worker to stop; a closed pipe means it already exited."""
        try:
            with worker.send_lock:
                worker.connection.send({"type": "stop"})
        except (BrokenPipeError, EOFError, OSError, ValueError):
            pass

    async def _monitor_worker(
        self,
        session: GameCatalogScrapeSession,
        worker: _ExtractionWorker,
    ) -> None:
        """Apply a worker's progress updates until its process exits."""
        try:
            while worker.process.is_alive():
                try:
                    has_message = await asyncio.to_thread(
                        worker.connection.poll, 0.5
                    )
                except (EOFError, OSError):
                    break
                if has_message:
                    self._drain_worker_messages(session, worker)
        finally:
            await asyncio.to_thread(worker.process.join, 15)
            if worker.process.is_alive():
                worker.process.terminate()
                await asyncio.to_thread(worker.process.join)
            self._drain_worker_messages(session, worker)
            if session.status in {"starting", "running"}:
                stopped = session.stop_requested.is_set()
                session.status = "cancelled" if stopped else "failed"
                if not stopped:
                    session.error = (
                        "The extraction worker exited without reporting a "
                        f"final state (exit code {worker.process.exitcode})."
                    )
            if session.finished_at is None:
                session.finished_at = datetime.now(UTC)
            session.desktop_port = None
            session.window_handle = None
            logger.info(
                "Web extraction worker exited session_id=%s status=%s "
                "exit_code=%s values=%s",
                session.id,
                session.status,
                worker.process.exitcode,
                len(session.titles),
            )
            self._workers.pop(session.id, None)
            worker.connection.close()
            worker.process.close()

    @staticmethod
    def _drain_worker_messages(
        session: GameCatalogScrapeSession, worker: _ExtractionWorker
    ) -> None:
        """Apply every pending update from one worker."""
        try:
            while worker.connection.poll():
                message = worker.connection.recv()
                if message.get("type") == "update":
                    _apply_worker_update(session, message)
        except (EOFError, OSError):
            return

    async def _run(self, session: GameCatalogScrapeSession) -> None:
        """Run the extraction and record its terminal state."""
        session.status = "running"
        logger.info(
            "Web extraction %s started: url=%s games_container=%r "
            "game_item=%r title_selector=%r",
            session.id,
            _url_origin(session.url),
            session.games_container,
            session.game_item,
            session.title_selector,
        )
        try:
            session.titles = list(await extract_page_text(session))
            session.status = "completed"
            logger.info(
                "Web extraction %s completed: loaded_items=%s values=%s",
                session.id,
                session.loaded_games,
                len(session.titles),
            )
        except asyncio.CancelledError:
            session.status = "cancelled"
            logger.info("Web extraction %s cancelled", session.id)
            raise
        except Exception as exc:
            session.status = "failed"
            lost = _browser_loss_message(session, exc)
            if lost is not None:
                logger.warning("Web extraction %s ended: %s", session.id, lost)
                session.error = lost
            else:
                logger.exception("Web extraction %s failed", session.id)
                session.error = str(exc) or "The web extraction failed."
        finally:
            session.finished_at = datetime.now(UTC)


_CLOSED_MARKERS = ("has been closed", "target crashed", "browser has disconnected")


def _browser_loss_message(
    session: GameCatalogScrapeSession, exc: BaseException
) -> str | None:
    """Explain a run that failed because its Chrome page or browser went away.

    Returns:
        A plain message for the operator, or ``None`` for other failures.
    """
    text = str(exc).lower()
    if session.browser_lost is None and not any(
        marker in text for marker in _CLOSED_MARKERS
    ):
        return None
    kept = (
        f" The {len(session.titles)} values found before that are kept."
        if session.titles
        else ""
    )
    if session.browser_lost == "page_crashed":
        cause = (
            "The page crashed in Chrome, usually because the server ran out "
            "of memory. Run fewer extractions at once or add memory."
        )
    elif session.browser_lost == "page_closed":
        cause = (
            "The browser tab or window was closed (for example with its close "
            "button in the live view)."
        )
    else:
        cause = (
            "Chrome closed unexpectedly, most often because the server ran "
            "out of memory and stopped it. Run fewer extractions at once, set "
            "MAX_ACTIVE_EXTRACTIONS lower, or add memory."
        )
    return cause + kept


def _worker_update(
    session: GameCatalogScrapeSession, sent_values: int
) -> dict[str, Any]:
    """Build a progress message with only the values not yet sent."""
    return {
        "type": "update",
        "status": session.status,
        "loaded_games": session.loaded_games,
        "new_titles": session.titles[sent_values:],
        "error": session.error,
        "warning": session.warning,
        "notice": session.notice,
        "games_container": session.games_container,
        "auto_scroll": session.auto_scroll,
        "load_more": session.load_more,
        "desktop_port": session.desktop_port,
        "window_handle": session.window_handle,
        "finished_at": session.finished_at,
    }


def _apply_worker_update(
    session: GameCatalogScrapeSession, message: dict[str, Any]
) -> None:
    """Copy a worker's progress message onto the API's session."""
    session.status = message["status"]
    session.loaded_games = message["loaded_games"]
    session.titles.extend(message["new_titles"])
    session.error = message["error"]
    session.warning = message["warning"]
    session.notice = message["notice"]
    session.games_container = message["games_container"]
    session.auto_scroll = message["auto_scroll"]
    session.load_more = message.get("load_more", session.load_more)
    session.desktop_port = message["desktop_port"]
    session.window_handle = message["window_handle"]
    if message["finished_at"] is not None:
        session.finished_at = message["finished_at"]


def _extraction_worker(
    session_id: str,
    url: str,
    games_container: str,
    game_item: str,
    title_selector: str,
    auto_scroll: bool,
    connection: Connection,
    load_more: bool = True,
    load_more_selector: str | None = None,
) -> None:
    """Run one extraction in its own Python process.

    A listener thread turns a ``stop`` message (or the API going away) into
    ``session.stop_requested``. Progress, including only the newly found
    values, is sent back every :data:`WORKER_UPDATE_SECONDS`.
    """
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s:     [extraction %(process)d] %(message)s",
    )
    session = GameCatalogScrapeSession(
        id=session_id,
        url=url,
        games_container=games_container,
        game_item=game_item,
        title_selector=title_selector,
        auto_scroll=auto_scroll,
        load_more=load_more,
        load_more_selector=load_more_selector,
    )
    send_lock = threading.Lock()
    sent_values = 0

    def send_update() -> None:
        nonlocal sent_values
        message = _worker_update(session, sent_values)
        try:
            with send_lock:
                connection.send(message)
        except (BrokenPipeError, EOFError, OSError, ValueError):
            session.stop_requested.set()
            return
        sent_values += len(message["new_titles"])

    def listen_for_stop() -> None:
        try:
            while True:
                message = connection.recv()
                if not isinstance(message, dict):
                    continue
                if message.get("type") == "stop":
                    break
                if message.get("type") == "auto_scroll":
                    session.auto_scroll = bool(message.get("enabled"))
                if message.get("type") == "options":
                    session.auto_scroll = bool(message.get("auto_scroll"))
                    session.load_more = bool(message.get("load_more"))
                if message.get("type") == "wheel":
                    fx, fy, delta_x, delta_y = message["event"]
                    session.wheel_events.put(
                        (float(fx), float(fy), float(delta_x), float(delta_y))
                    )
        except (EOFError, OSError):
            pass  # The API closed the pipe: stop rather than run orphaned.
        session.stop_requested.set()

    threading.Thread(
        target=listen_for_stop, name="extraction-stop-listener", daemon=True
    ).start()

    async def run_worker() -> None:
        run = asyncio.create_task(
            GameCatalogScrapeManager(use_worker_processes=False)._run(session)
        )
        while not run.done():
            send_update()
            await asyncio.wait({run}, timeout=WORKER_UPDATE_SECONDS)
        await run
        send_update()

    try:
        asyncio.run(run_worker())
    finally:
        connection.close()


async def extract_page_text(
    session: GameCatalogScrapeSession,
) -> list[str]:
    """Load matching page items and return selected text using server Chrome.

    Args:
        session: Session whose loaded-game progress is updated during scrolling.

    Returns:
        Selected text values in page order.

    Raises:
        RuntimeError: If the page does not load, or Stop is pressed
            before any value matched.
        Exception: If navigation or browser operations fail.
    """
    width, height = viewport_size()
    desktop = await _start_desktop(session)
    browser_headless = False if desktop is not None else headless()
    launch_env = os.environ.copy()
    if desktop is not None:
        launch_env["DISPLAY"] = desktop.display
    # Without a private desktop, a headed local Chrome opens on this machine's
    # own screen; remember which windows existed so the new one can be found.
    mirror_local_window = desktop is None and not browser_headless
    existing_windows = (
        await asyncio.to_thread(chrome_windows) if mirror_local_window else set()
    )
    try:
        async with async_playwright() as playwright:
            logger.info(
                "Starting extraction browser for %s: url=%s headless=%s "
                "viewport=%sx%s display=%s",
                session.id,
                _url_origin(session.url),
                browser_headless,
                width,
                height,
                desktop.display if desktop is not None else None,
            )
            browser = await playwright.chromium.launch(
                channel="chrome",
                headless=browser_headless,
                args=DESKTOP_LAUNCH_ARGS if desktop is not None else LAUNCH_ARGS,
                ignore_default_args=["--enable-automation"],
                env=launch_env,
            )
            return await _extract_with_browser(
                session,
                browser,
                width,
                height,
                existing_windows if mirror_local_window else None,
            )
    finally:
        session.desktop_port = None
        session.window_handle = None
        if desktop is not None:
            await asyncio.to_thread(desktop.stop)


_SIMPLE_COMPOUND_SELECTOR = re.compile(
    r"^(?P<base>[A-Za-z][\w-]*|[A-Za-z][\w-]*#[\w-]+|#[\w-]+|)"
    r"(?P<classes>(?:\.[\w-]+)+)$"
)


async def _relaxed_container(
    page: Page, session: GameCatalogScrapeSession
) -> str | None:
    """Find the container again after the site renamed its classes.

    Only simple compound selectors such as ``div.list.list--partial`` are
    relaxed, by dropping trailing classes one at a time. A candidate is used
    only when it is unique on the page and still holds the configured items,
    so the run never wanders onto an unrelated element.

    Returns:
        The relaxed selector, or ``None`` when none fits.
    """
    match = _SIMPLE_COMPOUND_SELECTOR.match(session.games_container.strip())
    if match is None:
        return None
    base = match["base"]
    classes = match["classes"].split(".")[1:]
    for keep in range(len(classes) - 1, -1, -1):
        candidate = base + "".join(f".{name}" for name in classes[:keep])
        if not candidate:
            return None
        containers = page.locator(candidate)
        if await containers.count() != 1:
            continue
        if await containers.locator(session.game_item).count() > 0:
            return candidate
    return None


_SECURITY_CHECK_TITLES = (
    "just a moment",
    "attention required",
    "checking your browser",
    "security check",
    "verify you are human",
    "access denied",
)


def _is_security_check(page_title: str) -> bool:
    """Whether a page title looks like a bot check or access gate."""
    title = page_title.strip().lower()
    return "cloudflare" in title or any(
        marker in title for marker in _SECURITY_CHECK_TITLES
    )


async def _wait_for_container(
    page: Page, session: GameCatalogScrapeSession
) -> None:
    """Wait, until Stop, for the configured container to appear.

    Runs never give up on their own: sites often redirect a deep link to
    their homepage, show a consent or age gate, or load the list late. The
    operator can fix that in the live browser view, and extraction starts
    as soon as the container shows up. ``session.warning`` explains the wait.

    Raises:
        RuntimeError: If Stop is pressed before the container appeared.
    """
    logger.info(
        "Waiting for extraction container for %s: selector=%r",
        session.id,
        session.games_container,
    )
    warned_for: str | None = None
    while True:
        try:
            await page.locator(session.games_container).wait_for(
                state="attached", timeout=CONTAINER_POLL_MS
            )
        except PlaywrightTimeoutError:
            if session.stop_requested.is_set():
                raise RuntimeError(
                    "Stopped before the container "
                    f"({session.games_container}) appeared. "
                    f"{_page_location_hint(session.url, page.url)}"
                ) from None
            if warned_for != page.url:
                warned_for = page.url
                try:
                    page_title = await page.title()
                except PlaywrightError:
                    page_title = ""
                if _is_security_check(page_title):
                    session.warning = (
                        f"The site is showing a security check ({page_title!r})."
                        " It often clears on its own after a few seconds; if"
                        " it asks you to confirm you are human, complete it in"
                        " the live browser view. Extraction starts once the"
                        " list appears."
                    )
                else:
                    session.warning = (
                        "Waiting for the container "
                        f"({session.games_container}). "
                        f"{_page_location_hint(session.url, page.url)} "
                        "Open the right page in the live browser view, or "
                        "check the selector; extraction starts as soon as it "
                        "appears."
                    )
                logger.warning(
                    "Extraction container not found yet for %s: url=%s "
                    "title=%r selector=%r",
                    session.id,
                    _url_origin(page.url),
                    page_title,
                    session.games_container,
                )
            continue
        if session.warning is not None:
            logger.info("Extraction %s: container appeared", session.id)
        session.warning = None
        return


def _page_location_hint(requested_url: str, current_url: str) -> str:
    """Describe where the browser is, calling out a redirect."""
    requested = urlsplit(requested_url)
    current = urlsplit(current_url)
    where = f"{current.hostname or current_url}{current.path or '/'}"
    if (requested.hostname, requested.path.rstrip("/")) != (
        current.hostname,
        current.path.rstrip("/"),
    ):
        return (
            f"The site redirected to {where} instead of "
            f"{requested.hostname}{requested.path or '/'}."
        )
    return f"The browser is on {where}."


async def _forward_wheel_events(
    page: Page, session: GameCatalogScrapeSession, width: int, height: int
) -> None:
    """Replay live-view wheel scrolls inside the page until cancelled.

    Uses Playwright's mouse so the scroll reaches the element under the
    pointer (nested scroll areas included), whatever window holds focus.
    """
    while True:
        try:
            fx, fy, delta_x, delta_y = session.wheel_events.get_nowait()
        except queue.Empty:
            await asyncio.sleep(0.05)
            continue
        try:
            await page.mouse.move(fx * width, fy * height)
            await page.mouse.wheel(delta_x, delta_y)
        except PlaywrightError as exc:
            logger.info("Extraction %s: wheel scroll failed: %s", session.id, exc)


async def _collect_titles(
    page: Page, session: GameCatalogScrapeSession, seen: set[str]
) -> int:
    """Append newly visible values to ``session.titles`` in page order.

    Values are de-duplicated, so lists that unload items scrolled out of view
    (virtualized lists) still accumulate everything that was ever shown.

    Returns:
        How many new values were added.
    """
    values = await page.evaluate(
        COLLECT_TITLES_SCRIPT,
        {
            "containerSelector": session.games_container,
            "itemSelector": session.game_item,
            "titleSelector": session.title_selector,
        },
    )
    added = 0
    for value in values:
        if value not in seen:
            seen.add(value)
            session.titles.append(value)
            added += 1
    return added


async def _click_load_more(
    page: Page, session: GameCatalogScrapeSession, *, scroll_into_view: bool
) -> bool:
    """Click the run's "Load more" button if one is on the page.

    Returns:
        Whether a button was clicked.
    """
    try:
        clicked = await page.evaluate(
            LOAD_MORE_SCRIPT,
            {
                "containerSelector": session.games_container,
                "buttonSelector": session.load_more_selector,
                "scrollIntoView": scroll_into_view,
            },
        )
    except PlaywrightError as exc:
        logger.info("Extraction %s: load-more click failed: %s", session.id, exc)
        return False
    if clicked:
        logger.info(
            "Extraction %s: clicked %r to load more items", session.id, clicked
        )
    return bool(clicked)


async def _wait_unless_stopped(
    page: Page, session: GameCatalogScrapeSession, timeout_ms: int
) -> None:
    """Wait up to ``timeout_ms``; return early on Stop or a scroll toggle."""
    waited = 0
    auto_scroll = session.auto_scroll
    while (
        waited < timeout_ms
        and not session.stop_requested.is_set()
        and session.auto_scroll == auto_scroll
    ):
        step = min(250, timeout_ms - waited)
        await page.wait_for_timeout(step)
        waited += step


async def _start_desktop(
    session: GameCatalogScrapeSession,
) -> NetworkCaptureDesktop | None:
    """Start a private Xvfb + Openbox + x11vnc desktop for one extraction.

    The desktop is what the client mirrors with noVNC, so the operator sees
    the whole Chrome window: address bar, tabs, and window controls. On
    Windows/macOS, or when ``BROWSER_HEADLESS`` is set, no desktop is started.
    A missing desktop component only disables the live view; the extraction
    still runs on the shared server display.
    """
    starter = asyncio.ensure_future(
        asyncio.to_thread(start_network_capture_desktop, set_display_env=False)
    )
    try:
        desktop = await asyncio.shield(starter)
    except asyncio.CancelledError:
        # The thread keeps running after cancellation; stop what it started.
        try:
            started = await starter
        except (OSError, RuntimeError):
            started = None
        if started is not None:
            await asyncio.to_thread(started.stop)
        raise
    except (OSError, RuntimeError) as exc:
        logger.warning(
            "Live browser view unavailable for extraction %s: %s",
            session.id,
            exc,
        )
        return None
    if desktop is not None:
        session.desktop_port = desktop.port
        logger.info(
            "Extraction %s desktop display=%s vnc_port=%s",
            session.id,
            desktop.display,
            desktop.port,
        )
    return desktop


async def _extract_with_browser(
    session: GameCatalogScrapeSession,
    browser: Browser,
    width: int,
    height: int,
    existing_windows: set[int] | None = None,
) -> list[str]:
    """Run one extraction in an already launched browser, then close it.

    Args:
        existing_windows: Chrome windows open before launch. When given, the
            new local Chrome window is located so the client can mirror it.
    """
    context = None
    wheel_forwarder: asyncio.Task[None] | None = None
    try:
        public_hosts: dict[str, bool] = {}
        if not await _is_public_http_url(session.url, public_hosts):
            raise RuntimeError(
                "Extraction is limited to publicly reachable HTTP(S) pages."
            )
        context = await browser.new_context(
            viewport={"width": width, "height": height},
            device_scale_factor=1,
            # Service-worker fetches bypass page.route(), which would let
            # images (and private-network requests) through the guard below.
            service_workers="block",
        )
        page = await context.new_page()

        def note_loss(reason: str) -> None:
            # Keep the most telling cause: a crash or exit beats a close.
            if session.browser_lost in {None, "page_closed"}:
                session.browser_lost = reason

        page.on("crash", lambda _page: note_loss("page_crashed"))
        page.on("close", lambda _page: note_loss("page_closed"))
        browser.on("disconnected", lambda _browser: note_loss("browser_exited"))
        wheel_forwarder = asyncio.create_task(
            _forward_wheel_events(page, session, width, height)
        )
        if existing_windows is not None:
            session.window_handle = await asyncio.to_thread(
                find_new_chrome_window, existing_windows
            )
            logger.info(
                "Extraction %s local window mirror=%s",
                session.id,
                session.window_handle is not None,
            )

        async def guard_request(route: Route) -> None:
            await _guard_request(route, public_hosts)

        await page.route("**/*", guard_request)
        response = await page.goto(
            session.url,
            wait_until="domcontentloaded",
            timeout=60_000,
        )
        response_status = response.status if response is not None else None
        page_title = await page.title()
        logger.info(
            "Extraction navigation completed for %s: "
            "status=%s url=%s title=%r",
            session.id,
            response_status,
            _url_origin(page.url),
            page_title,
        )
        if response_status is not None and response_status >= 400:
            block_detail = (
                " (Cloudflare access block)"
                if "cloudflare" in page_title.lower()
                else ""
            )
            logger.warning(
                "Extraction navigation rejected for %s: "
                "status=%s url=%s title=%r",
                session.id,
                response_status,
                _url_origin(page.url),
                page_title,
            )
            # Bot-check pages (e.g. Cloudflare's "Just a moment...") answer
            # 403 first and often clear on their own in a real browser, or
            # once the operator completes them in the live view. Keep the run
            # alive and wait for the list instead of failing outright.
            session.warning = (
                f"The website returned HTTP {response_status}{block_detail}. "
                "If the live view shows a security check, complete it there; "
                "the run continues once the list appears."
            )

        await _wait_for_container(page, session)
        await page.wait_for_timeout(2_000)

        container = page.locator(session.games_container)
        games = container.locator(session.game_item)
        seen: set[str] = set()
        await _collect_titles(page, session, seen)
        previous_count = await games.count()
        session.loaded_games = max(previous_count, len(session.titles))
        idle_rounds = 0
        scroll_number = 0

        # Keep discovering until the operator presses Stop.
        while not session.stop_requested.is_set():
            if not session.auto_scroll:
                # Manual mode: the operator scrolls the live view; keep
                # picking up whatever values they reveal.
                new_values = await _collect_titles(page, session, seen)
                session.loaded_games = max(
                    session.loaded_games, len(session.titles)
                )
                if new_values:
                    logger.info(
                        "Extraction %s (manual scrolling): values=%s new=%s",
                        session.id,
                        len(session.titles),
                        new_values,
                    )
                elif session.load_more:
                    # Press "Load more" without moving the operator's view.
                    await _click_load_more(page, session, scroll_into_view=False)
                idle_rounds = 0
                await _wait_unless_stopped(page, session, MANUAL_POLL_MS)
                continue
            scroll_number += 1
            scroll_result = await page.evaluate(
                SCROLL_STEP_SCRIPT,
                {
                    "containerSelector": session.games_container,
                    "scrollPixels": SCROLL_PIXELS,
                },
            )
            if scroll_result["target"] == "missing":
                # The page may be reloading, the operator navigated, or the
                # site changed the container's classes (some catalogs drop a
                # modifier class once more items load). Follow a renamed
                # container when the items are still there; otherwise keep
                # what was found and wait for the container to come back.
                relaxed = await _relaxed_container(page, session)
                if relaxed is not None:
                    previous_selector = session.games_container
                    session.games_container = relaxed
                    container = page.locator(relaxed)
                    games = container.locator(session.game_item)
                    session.warning = None
                    session.notice = (
                        f"The site renamed the list container, so the run "
                        f"switched from {previous_selector} to {relaxed}."
                    )
                    logger.info(
                        "Extraction %s: container selector %r -> %r",
                        session.id,
                        previous_selector,
                        relaxed,
                    )
                    continue
                if session.warning is None:
                    logger.warning(
                        "Extraction %s: container %r left the page after "
                        "%s values",
                        session.id,
                        session.games_container,
                        len(session.titles),
                    )
                session.warning = (
                    f"The container ({session.games_container}) is no longer "
                    "on the page. The site may have changed its classes "
                    "after loading more items; if so, start a new run with "
                    "fewer classes in the container selector. Values found "
                    "so far are kept."
                )
                await _wait_unless_stopped(page, session, IDLE_POLL_MS)
                continue
            session.warning = None
            await page.wait_for_timeout(SCROLL_WAIT_MS)

            current_count = await games.count()
            scroll_metrics = await page.evaluate(
                SCROLL_METRICS_SCRIPT,
                {
                    "containerSelector": session.games_container,
                    "itemSelector": session.game_item,
                },
            )
            at_bottom = bool(scroll_metrics["atBottom"])

            if at_bottom and current_count <= previous_count:
                try:
                    await page.wait_for_function(
                        "({ containerSelector, itemSelector, count }) => "
                        "[...document.querySelectorAll(containerSelector)]"
                        ".reduce((total, container) => total + "
                        "container.querySelectorAll(itemSelector).length, 0) "
                        "> count",
                        arg={
                            "containerSelector": session.games_container,
                            "itemSelector": session.game_item,
                            "count": previous_count,
                        },
                        timeout=NEW_GAMES_TIMEOUT_MS,
                    )
                except PlaywrightTimeoutError:
                    if session.load_more and await _click_load_more(
                        page, session, scroll_into_view=True
                    ):
                        await page.wait_for_timeout(NEW_ITEMS_AFTER_CLICK_MS)
                current_count = await games.count()

            new_values = await _collect_titles(page, session, seen)
            session.loaded_games = max(
                session.loaded_games, current_count, len(session.titles)
            )
            if new_values or current_count > previous_count:
                idle_rounds = 0
                logger.info(
                    "Extraction %s scroll %s: items=%s values=%s new=%s "
                    "at_bottom=%s",
                    session.id,
                    scroll_number,
                    current_count,
                    len(session.titles),
                    new_values,
                    at_bottom,
                )
            else:
                idle_rounds += 1
                if idle_rounds == STABLE_LIMIT:
                    logger.info(
                        "Extraction %s: no new items after %s rounds; "
                        "watching for more until stopped (values=%s)",
                        session.id,
                        idle_rounds,
                        len(session.titles),
                    )
                if idle_rounds >= STABLE_LIMIT:
                    await _wait_unless_stopped(page, session, IDLE_POLL_MS)
            previous_count = current_count

        if not session.titles:
            raise RuntimeError(
                "Stopped before any values matched the configured selectors."
            )
        logger.info(
            "Web extraction %s stopped by the operator with %s values",
            session.id,
            len(session.titles),
        )
        return session.titles
    finally:
        if wheel_forwarder is not None:
            wheel_forwarder.cancel()
            await asyncio.gather(wheel_forwarder, return_exceptions=True)
        try:
            if context is not None:
                await context.close()
        finally:
            await browser.close()


manager = GameCatalogScrapeManager()


async def _guard_request(
    route: Route, public_hosts: dict[str, bool]
) -> None:
    """Block private-network requests and skip images, video and fonts."""
    if route.request.resource_type in _SKIPPED_RESOURCE_TYPES:
        await route.abort()
        return
    if await _is_public_http_url(route.request.url, public_hosts):
        await route.continue_()
        return

    logger.warning(
        "Blocked non-public request during extraction: host=%r",
        urlsplit(route.request.url).hostname,
    )
    await route.abort()


async def _is_public_http_url(
    url: str, public_hosts: dict[str, bool]
) -> bool:
    """Allow only public HTTP(S) hosts in the browser's network requests."""
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme in {"data", "blob", "about"}:
        return True
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False

    hostname = parsed.hostname.lower()
    if hostname not in public_hosts:
        try:
            address = ipaddress.ip_address(hostname)
        except ValueError:
            try:
                records = await asyncio.to_thread(
                    socket.getaddrinfo,
                    hostname,
                    port or (443 if parsed.scheme == "https" else 80),
                    type=socket.SOCK_STREAM,
                )
            except OSError:
                public_hosts[hostname] = False
            else:
                addresses = {
                    ipaddress.ip_address(record[4][0].split("%", maxsplit=1)[0])
                    for record in records
                }
                public_hosts[hostname] = bool(addresses) and all(
                    item.is_global for item in addresses
                )
        else:
            public_hosts[hostname] = address.is_global

    return public_hosts[hostname]


def _url_origin(url: str) -> str:
    """Return a URL origin for logs without its path, query, or credentials."""
    try:
        parsed = urlsplit(url)
        if not parsed.scheme or not parsed.hostname:
            return "<invalid URL>"
        hostname = parsed.hostname
        if ":" in hostname:
            hostname = f"[{hostname}]"
        port = f":{parsed.port}" if parsed.port is not None else ""
    except ValueError:
        return "<invalid URL>"
    return f"{parsed.scheme}://{hostname}{port}"
