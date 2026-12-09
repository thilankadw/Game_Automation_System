"""Server-side extraction of text from selector-configured web pages."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import socket
import sys
import threading
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit

from fastapi import HTTPException, status
from playwright.async_api import Browser, Page, Route, async_playwright
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from app.schemas.game_catalog import (
    DEFAULT_GAME_ITEM,
    DEFAULT_GAMES_CONTAINER,
    DEFAULT_TITLE_SELECTOR,
    DEFAULT_URL,
)
from app.services.browser import LAUNCH_ARGS, headless, viewport_size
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
STOP_GRACE_SECONDS = 30
COLLECT_TITLES_SCRIPT = """({containerSelector, itemSelector, titleSelector}) => {
    const values = [];
    for (const container of document.querySelectorAll(containerSelector)) {
        for (const item of container.querySelectorAll(itemSelector)) {
            const title = item.querySelector(titleSelector);
            const text = title ? (title.textContent || "").trim() : "";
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
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None
    desktop_port: int | None = field(default=None, repr=False)
    window_handle: int | None = field(default=None, repr=False)
    # Set by Stop. A threading.Event because the extraction may run on its
    # own event loop in a worker thread (see _extract_on_subprocess_capable_loop).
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
    def window_available(self) -> bool:
        """Return whether a local Chrome window can be mirrored (Windows)."""
        return self.status in {"starting", "running"} and (
            self.window_handle is not None
        )


class GameCatalogScrapeManager:
    """Manage background web extractions and their in-memory results."""

    def __init__(self) -> None:
        self._sessions: dict[str, GameCatalogScrapeSession] = {}

    def start(
        self,
        url: str = DEFAULT_URL,
        games_container: str = DEFAULT_GAMES_CONTAINER,
        game_item: str = DEFAULT_GAME_ITEM,
        title_selector: str = DEFAULT_TITLE_SELECTOR,
    ) -> GameCatalogScrapeSession:
        """Start an extraction unless another one is still active.

        Returns:
            The newly created extraction session.

        Raises:
            HTTPException: If an extraction is already running.
        """
        if any(
            session.status in {"starting", "running"}
            for session in self._sessions.values()
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A web extraction is already running.",
            )

        session = GameCatalogScrapeSession(
            id=uuid.uuid4().hex,
            url=url,
            games_container=games_container,
            game_item=game_item,
            title_selector=title_selector,
        )
        self._sessions[session.id] = session
        self._prune_sessions()
        session.task = asyncio.create_task(self._run(session))
        return session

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

    async def stop(self, session_id: str) -> None:
        """Finish an active extraction and keep the values found so far.

        The extraction loop sees the stop request, returns what it collected,
        and closes its browser, so the run ends as ``completed``. If it does
        not finish within :data:`STOP_GRACE_SECONDS` (for example while a slow
        page is still loading), it is cancelled instead.

        Args:
            session_id: Session ID returned by :meth:`start`.
        """
        session = self.get(session_id)
        if session.task is None or session.task.done():
            return
        session.stop_requested.set()
        try:
            await asyncio.wait_for(
                asyncio.shield(session.task), timeout=STOP_GRACE_SECONDS
            )
        except TimeoutError:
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
        """Cancel active extractions before the API shuts down."""
        tasks = [
            session.task
            for session in self._sessions.values()
            if session.task is not None and not session.task.done()
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _prune_sessions(self) -> None:
        """Keep completed session history bounded."""
        while len(self._sessions) > 20:
            oldest_id, oldest = next(iter(self._sessions.items()))
            if oldest.status in {"starting", "running"}:
                break
            del self._sessions[oldest_id]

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
            session.titles = list(
                await _extract_on_subprocess_capable_loop(session)
            )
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
            logger.exception("Web extraction %s failed", session.id)
            session.status = "failed"
            session.error = str(exc) or "The web extraction failed."
        finally:
            session.finished_at = datetime.now(UTC)


def _loop_can_spawn_subprocesses() -> bool:
    """Return whether the running loop can start Playwright's driver.

    On Windows only the Proactor loop supports subprocesses. uvicorn picks the
    Selector loop when started with ``--reload`` and without ``--loop none``.
    """
    if sys.platform != "win32":
        return True
    proactor = getattr(asyncio, "ProactorEventLoop", None)
    return proactor is not None and isinstance(
        asyncio.get_running_loop(), proactor
    )


async def _extract_on_subprocess_capable_loop(
    session: GameCatalogScrapeSession,
) -> list[str]:
    """Run :func:`extract_page_text`, on a private Proactor loop if needed.

    When the API's loop cannot spawn Chrome, the extraction runs on its own
    Proactor loop in a worker thread, so web extraction works however uvicorn
    was started. Cancelling this coroutine cancels the extraction there too.
    """
    if _loop_can_spawn_subprocesses():
        return await extract_page_text(session)

    outer_loop = asyncio.get_running_loop()
    result: asyncio.Future[list[str]] = outer_loop.create_future()
    ready = threading.Event()
    handles: dict[str, object] = {}

    def settle(outcome: list[str] | BaseException) -> None:
        if result.done():
            return
        if isinstance(outcome, BaseException):
            result.set_exception(outcome)
        else:
            result.set_result(outcome)

    def worker() -> None:
        loop = asyncio.ProactorEventLoop()  # type: ignore[attr-defined]
        asyncio.set_event_loop(loop)
        try:
            task = loop.create_task(extract_page_text(session))
            handles["loop"] = loop
            handles["task"] = task
            ready.set()
            try:
                outcome: list[str] | BaseException = loop.run_until_complete(task)
            except BaseException as exc:  # noqa: BLE001 - relayed to the caller.
                outcome = exc
            outer_loop.call_soon_threadsafe(settle, outcome)
        finally:
            ready.set()
            loop.close()

    thread = threading.Thread(
        target=worker, name=f"web-extraction-{session.id}", daemon=True
    )
    thread.start()
    try:
        return await asyncio.shield(result)
    except asyncio.CancelledError:
        await asyncio.to_thread(ready.wait)
        loop = handles.get("loop")
        task = handles.get("task")
        if isinstance(loop, asyncio.AbstractEventLoop) and isinstance(
            task, asyncio.Task
        ):
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                pass  # The extraction already finished and closed its loop.
        # Wait for the browser and private desktop to close before returning.
        await asyncio.to_thread(thread.join)
        raise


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
                args=LAUNCH_ARGS,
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


async def _wait_unless_stopped(
    page: Page, session: GameCatalogScrapeSession, timeout_ms: int
) -> None:
    """Wait up to ``timeout_ms``, returning early once Stop is pressed."""
    waited = 0
    while waited < timeout_ms and not session.stop_requested.is_set():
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
    try:
        public_hosts: dict[str, bool] = {}
        if not await _is_public_http_url(session.url, public_hosts):
            raise RuntimeError(
                "Extraction is limited to publicly reachable HTTP(S) pages."
            )
        context = await browser.new_context(
            viewport={"width": width, "height": height},
            device_scale_factor=1,
        )
        page = await context.new_page()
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
            raise RuntimeError(
                f"The website returned HTTP {response_status}"
                f"{block_detail}. Check access from the API host."
            )

        try:
            logger.info(
                "Waiting for extraction container for %s: selector=%r",
                session.id,
                session.games_container,
            )
            await page.locator(session.games_container).wait_for(
                state="attached",
                timeout=20_000,
            )
        except PlaywrightTimeoutError as exc:
            logger.warning(
                "Extraction container did not load for %s: "
                "url=%s title=%r status=%s selector=%r",
                session.id,
                _url_origin(page.url),
                page_title,
                response_status,
                session.games_container,
            )
            raise RuntimeError(
                "The page loaded without the configured container "
                f"({session.games_container}). Page title: {page_title!r}."
            ) from exc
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
            scroll_number += 1
            scroll_result = await page.evaluate(
                SCROLL_STEP_SCRIPT,
                {
                    "containerSelector": session.games_container,
                    "scrollPixels": SCROLL_PIXELS,
                },
            )
            if scroll_result["target"] == "missing":
                # The page may be reloading or the operator navigated; keep
                # waiting for the container to come back.
                logger.info(
                    "Extraction %s: container not on the page; waiting",
                    session.id,
                )
                await _wait_unless_stopped(page, session, IDLE_POLL_MS)
                continue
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
                    pass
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
        try:
            if context is not None:
                await context.close()
        finally:
            await browser.close()


manager = GameCatalogScrapeManager()


async def _guard_request(
    route: Route, public_hosts: dict[str, bool]
) -> None:
    """Block private-network requests and skip image downloads."""
    if route.request.resource_type == "image":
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
