"""Server-side extraction of text from selector-configured web pages."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit

from fastapi import HTTPException, status
from playwright.async_api import Route, async_playwright
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from app.schemas.game_catalog import (
    DEFAULT_GAME_ITEM,
    DEFAULT_GAMES_CONTAINER,
    DEFAULT_TITLE_SELECTOR,
    DEFAULT_URL,
)
from app.services.browser import LAUNCH_ARGS, headless, viewport_size

logger = logging.getLogger(__name__)

SCROLL_PIXELS = 900
SCROLL_WAIT_MS = 300
NEW_GAMES_TIMEOUT_MS = 6_000
STABLE_LIMIT = 2
MAX_SCROLLS = 2_000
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
    task: asyncio.Task[None] | None = field(default=None, repr=False)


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
        """Cancel an active extraction and close its browser.

        Args:
            session_id: Session ID returned by :meth:`start`.
        """
        session = self.get(session_id)
        if session.task is None or session.task.done():
            return
        session.task.cancel()
        try:
            await session.task
        except asyncio.CancelledError:
            pass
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
            session.titles = await extract_page_text(session)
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


async def extract_page_text(
    session: GameCatalogScrapeSession,
) -> list[str]:
    """Load matching page items and return selected text using server Chrome.

    Args:
        session: Session whose loaded-game progress is updated during scrolling.

    Returns:
        Selected text values in page order.

    Raises:
        RuntimeError: If the page does not load or does not stabilize.
        Exception: If navigation or browser operations fail.
    """
    browser_headless = headless()
    width, height = viewport_size()
    async with async_playwright() as playwright:
        logger.info(
            "Starting extraction browser for %s: url=%s headless=%s "
            "viewport=%sx%s",
            session.id,
            session.url,
            browser_headless,
            width,
            height,
        )
        browser = await playwright.chromium.launch(
            channel="chrome",
            headless=browser_headless,
            args=LAUNCH_ARGS,
            ignore_default_args=["--enable-automation"],
        )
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
            previous_count = await games.count()
            session.loaded_games = previous_count
            stable_count = 0
            stabilized = False

            for scroll_number in range(1, MAX_SCROLLS + 1):
                scroll_result = await page.evaluate(
                    SCROLL_STEP_SCRIPT,
                    {
                        "containerSelector": session.games_container,
                        "scrollPixels": SCROLL_PIXELS,
                    },
                )
                if scroll_result["target"] == "missing":
                    raise RuntimeError(
                        "The configured container disappeared while scrolling."
                    )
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
                    scroll_metrics = await page.evaluate(
                        SCROLL_METRICS_SCRIPT,
                        {
                            "containerSelector": session.games_container,
                            "itemSelector": session.game_item,
                        },
                    )
                    at_bottom = bool(scroll_metrics["atBottom"])

                if current_count > previous_count:
                    session.loaded_games = current_count
                    stable_count = 0
                else:
                    stable_count += 1

                logger.info(
                    "Extraction %s scroll %s: items=%s stable=%s/%s "
                    "at_bottom=%s target=%s moved=%s",
                    session.id,
                    scroll_number,
                    current_count,
                    stable_count,
                    STABLE_LIMIT,
                    at_bottom,
                    scroll_metrics["target"],
                    scroll_result["moved"],
                )
                if (
                    not scroll_result["moved"]
                    and not at_bottom
                    and current_count <= previous_count
                ):
                    raise RuntimeError(
                        "The browser could not advance the configured "
                        "scrollable area."
                    )
                if (
                    at_bottom and stable_count >= STABLE_LIMIT
                ):
                    stabilized = True
                    break

                previous_count = current_count

            if not stabilized:
                logger.error(
                    "Extraction %s did not stabilize after %s scrolls; "
                    "last_item_count=%s",
                    session.id,
                    MAX_SCROLLS,
                    session.loaded_games,
                )
                raise RuntimeError(
                    f"The page did not stabilize after {MAX_SCROLLS} scrolls."
                )

            titles: list[str] = []
            for game in await games.all():
                title = await game.locator(
                    session.title_selector
                ).first.text_content()
                if title and title.strip():
                    titles.append(title.strip())
            if not titles:
                raise RuntimeError(
                    "The page loaded, but no values matched the configured "
                    "selectors."
                )
            session.loaded_games = max(session.loaded_games, len(titles))
            logger.info(
                "Web extraction %s returned %s values from %s items",
                session.id,
                len(titles),
                session.loaded_games,
            )
            return titles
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
