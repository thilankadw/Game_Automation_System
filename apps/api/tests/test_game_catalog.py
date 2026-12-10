"""Tests for selector-based web page extraction."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Self

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from playwright.async_api import Route
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from app.services import game_catalog


class FakeTitles:
    """Provide catalog title text without opening a real browser."""

    async def text_content(self) -> str:
        return "  Lucky Star  "


class FakeGames:
    """Mimic the subset of a Playwright locator used by the scraper."""

    first: FakeTitles

    def __init__(self, title_selector: str) -> None:
        self.first = FakeTitles()
        self.title_selector = title_selector

    def locator(self, selector: str) -> "FakeGames":
        assert selector == self.title_selector
        return self

    async def count(self) -> int:
        return 2

    async def all(self) -> list["FakeGames"]:
        return [
            self,
            FakeGamesWithoutTitle(self.title_selector),
        ]


class FakeGamesWithoutTitle(FakeGames):
    """Provide one card without a title."""

    def __init__(self, title_selector: str) -> None:
        self.first = FakeEmptyTitle()
        self.title_selector = title_selector


class FakeEmptyTitle(FakeTitles):
    """Represent an empty card title."""

    async def text_content(self) -> str:
        return ""


class FakeContainer:
    """Mimic the configured container locator."""

    def __init__(self, session: game_catalog.GameCatalogScrapeSession) -> None:
        self.session = session

    def locator(self, selector: str) -> FakeGames:
        assert selector == self.session.game_item
        return FakeGames(self.session.title_selector)

    async def wait_for(self, *, state: str, timeout: int) -> None:
        assert state == "attached"
        assert timeout == game_catalog.CONTAINER_POLL_MS
        page = self.session.__dict__.get("_fake_missing_container")
        if page is not None and page["remaining"] > 0:
            page["remaining"] -= 1
            if page["remaining"] == 0 and page.get("stop"):
                self.session.stop_requested.set()
            raise PlaywrightTimeoutError("container not attached yet")


class FakeResponse:
    """Expose the response status returned by page navigation."""

    def __init__(self, status: int) -> None:
        self.status = status


class FakePage:
    """Mimic the browser page and its fixed catalog content."""

    def on(self, event: str, handler: object) -> None:
        self.handlers = getattr(self, "handlers", {})
        self.handlers[event] = handler

    def __init__(
        self,
        session: game_catalog.GameCatalogScrapeSession,
        response_status: int = 200,
        title: str = "AllSpins",
        bottom_sequence: list[bool] | None = None,
    ) -> None:
        self.response_status = response_status
        self.page_title = title
        self.url = session.url
        self.session = session
        self.bottom_sequence = bottom_sequence or [True]
        self.metrics_calls = 0
        self.scroll_calls = 0
        # Extraction runs until Stop; press it after this many scrolls.
        self.stop_after_scrolls = len(self.bottom_sequence)
        self.values = ["Lucky Star"]
        self.load_more_clicks = 0
        self.load_more_args: list[dict[str, object]] = []

    def locator(self, selector: str) -> FakeContainer:
        assert selector == self.session.games_container
        return FakeContainer(self.session)

    async def goto(
        self, url: str, *, wait_until: str, timeout: int
    ) -> FakeResponse:
        assert url == self.session.url
        assert wait_until == "domcontentloaded"
        assert timeout == 60_000
        return FakeResponse(self.response_status)

    async def title(self) -> str:
        return self.page_title

    async def route(
        self, pattern: str, handler: Callable[[Route], Awaitable[None]]
    ) -> None:
        assert pattern == "**/*"

    async def wait_for_timeout(self, timeout: int) -> None:
        assert timeout > 0

    async def wait_for_function(
        self, expression: str, *, arg: dict[str, object], timeout: int
    ) -> None:
        assert "querySelectorAll" in expression
        assert arg["count"] == 2
        assert arg["containerSelector"] == self.session.games_container
        assert arg["itemSelector"] == self.session.game_item
        assert timeout == game_catalog.NEW_GAMES_TIMEOUT_MS
        raise PlaywrightTimeoutError("no more catalog cards")

    async def evaluate(
        self, expression: str, arg: dict[str, object] | None = None
    ) -> dict[str, bool | str] | list[str] | None:
        if expression == game_catalog.LOAD_MORE_SCRIPT:
            assert arg["containerSelector"] == self.session.games_container
            assert arg["buttonSelector"] == self.session.load_more_selector
            self.load_more_args.append(arg)
            self.load_more_clicks += 1
            return None
        if expression == game_catalog.COLLECT_TITLES_SCRIPT:
            assert arg == {
                "containerSelector": self.session.games_container,
                "itemSelector": self.session.game_item,
                "titleSelector": self.session.title_selector,
            }
            return list(self.values)
        if expression == game_catalog.SCROLL_STEP_SCRIPT:
            assert arg == {
                "containerSelector": self.session.games_container,
                "scrollPixels": game_catalog.SCROLL_PIXELS,
            }
            self.scroll_calls += 1
            if self.scroll_calls >= self.stop_after_scrolls:
                self.session.stop_requested.set()
            return {"moved": True, "target": "element"}
        assert expression == game_catalog.SCROLL_METRICS_SCRIPT
        assert arg == {
            "containerSelector": self.session.games_container,
            "itemSelector": self.session.game_item,
        }
        index = min(self.metrics_calls, len(self.bottom_sequence) - 1)
        at_bottom = self.bottom_sequence[index]
        self.metrics_calls += 1
        return {
            "atBottom": at_bottom,
            "target": "element",
        }


class FakeContext:
    """Provide a page and record context cleanup."""

    def __init__(self, browser: "FakeBrowser") -> None:
        self.browser = browser

    async def new_page(self) -> FakePage:
        return self.browser.page

    async def close(self) -> None:
        self.browser.context_closed = True


class FakeBrowser:
    """Provide a context and record browser cleanup."""

    def on(self, event: str, handler: object) -> None:
        self.handlers = getattr(self, "handlers", {})
        self.handlers[event] = handler

    def __init__(
        self,
        session: game_catalog.GameCatalogScrapeSession,
        response_status: int = 200,
        title: str = "AllSpins",
        bottom_sequence: list[bool] | None = None,
    ) -> None:
        self.closed = False
        self.context_closed = False
        self.page = FakePage(
            session, response_status, title, bottom_sequence
        )

    async def new_context(
        self,
        *,
        viewport: dict[str, int],
        device_scale_factor: int,
        service_workers: str,
    ) -> FakeContext:
        assert viewport == {"width": 1440, "height": 900}
        assert device_scale_factor == 1
        # Service workers would bypass the request guard.
        assert service_workers == "block"
        return FakeContext(self)

    async def close(self) -> None:
        self.closed = True


class FakeChromium:
    """Record launch settings matching the capture browser configuration."""

    def __init__(
        self, browser: FakeBrowser, expected_headless: bool
    ) -> None:
        self.browser = browser
        self.expected_headless = expected_headless

    async def launch(self, **options: object) -> FakeBrowser:
        assert options["channel"] == "chrome"
        assert options["headless"] is self.expected_headless
        return self.browser


class FakePlaywright:
    """Provide a fake Playwright lifecycle."""

    def __init__(
        self, browser: FakeBrowser, expected_headless: bool
    ) -> None:
        self.chromium = FakeChromium(browser, expected_headless)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None


@pytest.mark.parametrize("expected_headless", [False, True])
def test_scrape_uses_configured_selectors_and_capture_browser(
    monkeypatch, expected_headless: bool
) -> None:
    """Keep scrolling to the actual bottom of a nested list."""
    session = game_catalog.GameCatalogScrapeSession(
        id="test-session",
        url="https://example.test/items",
        games_container="main.results",
        game_item="article.result",
        title_selector="h2.name",
    )
    monkeypatch.setattr(game_catalog, "headless", lambda: expected_headless)
    monkeypatch.setattr(game_catalog, "viewport_size", lambda: (1440, 900))
    monkeypatch.setattr(
        game_catalog, "_is_public_http_url", lambda *_args: _allow_public_url()
    )
    browser = FakeBrowser(
        session,
        bottom_sequence=[False, False, False, False, False, False, True],
    )
    monkeypatch.setattr(
        game_catalog,
        "async_playwright",
        lambda: FakePlaywright(browser, expected_headless),
    )

    titles = asyncio.run(game_catalog.extract_page_text(session))

    assert titles == ["Lucky Star"]
    assert session.loaded_games == 2
    assert browser.page.scroll_calls == 7
    assert browser.closed
    assert browser.context_closed


def test_scrape_keeps_running_through_http_error(monkeypatch) -> None:
    """A 403 bot check no longer ends the run: it warns and keeps going."""
    session = game_catalog.GameCatalogScrapeSession(id="blocked-session")
    browser = FakeBrowser(session, 403, "Just a moment...")
    browser.page.stop_after_scrolls = 1
    warnings: list[tuple[str, tuple[object, ...]]] = []

    def record_warning(message: str, *args: object) -> None:
        warnings.append((message, args))

    monkeypatch.setattr(
        game_catalog,
        "async_playwright",
        lambda: FakePlaywright(browser, False),
    )
    monkeypatch.setattr(game_catalog, "headless", lambda: False)
    monkeypatch.setattr(game_catalog, "viewport_size", lambda: (1440, 900))
    monkeypatch.setattr(
        game_catalog, "_is_public_http_url", lambda *_args: _allow_public_url()
    )
    monkeypatch.setattr(game_catalog.logger, "warning", record_warning)

    titles = asyncio.run(game_catalog.extract_page_text(session))

    assert titles == ["Lucky Star"]
    assert browser.closed
    assert any(403 in args for _message, args in warnings)


def test_security_check_titles() -> None:
    assert game_catalog._is_security_check("Just a moment...")
    assert game_catalog._is_security_check("Attention Required! | Cloudflare")
    assert not game_catalog._is_security_check("Stake7 Casino - Slots")


async def _allow_public_url() -> bool:
    """Avoid external DNS lookups in fake-browser tests."""
    return True


def test_extraction_rejects_private_network_targets() -> None:
    """Do not let user-supplied pages access local/private hosts."""
    cache: dict[str, bool] = {}

    assert not asyncio.run(
        game_catalog._is_public_http_url("http://127.0.0.1/", cache)
    )
    assert not asyncio.run(
        game_catalog._is_public_http_url("http://192.168.1.10/", cache)
    )
    assert asyncio.run(
        game_catalog._is_public_http_url("https://1.1.1.1/", cache)
    )


def test_url_origin_redacts_path_and_credentials() -> None:
    """Do not write user-supplied query or credential data to logs."""
    assert (
        game_catalog._url_origin(
            "https://user:password@example.test/private/path?token=secret"
        )
        == "https://example.test"
    )


def test_manager_records_completed_scrape(monkeypatch) -> None:
    """Store a scrape result and allow parallel jobs."""

    async def fake_scrape(
        session: game_catalog.GameCatalogScrapeSession,
    ) -> list[str]:
        session.loaded_games = 2
        return ["Lucky Star", "Moon Magic"]

    monkeypatch.setattr(game_catalog, "extract_page_text", fake_scrape)
    manager = game_catalog.GameCatalogScrapeManager(use_worker_processes=False)

    async def run() -> game_catalog.GameCatalogScrapeSession:
        session = manager.start()
        other = manager.start(url="https://example.test/other")
        assert session.task is not None and other.task is not None
        await asyncio.gather(session.task, other.task)
        assert other.status == "completed"
        return session

    session = asyncio.run(run())

    assert manager.get(session.id).status == "completed"
    assert session.titles == ["Lucky Star", "Moon Magic"]


def test_catalog_scrape_routes_return_and_poll_session(
    client: TestClient, monkeypatch
) -> None:
    """Accept and return per-run URL and selector configuration."""
    input_data = {
        "url": "https://example.test/products",
        "games_container": "#products",
        "game_item": ".product",
        "title_selector": ".product-name",
    }
    session = game_catalog.GameCatalogScrapeSession(
        id="catalog-session",
        **input_data,
        status="completed",
        loaded_games=2,
        titles=["Lucky Star", "Moon Magic"],
    )
    started_config: dict[str, str] = {}

    def start(**kwargs: str) -> game_catalog.GameCatalogScrapeSession:
        started_config.update(kwargs)
        return session

    monkeypatch.setattr(game_catalog.manager, "start", start)
    monkeypatch.setattr(game_catalog.manager, "get", lambda _session_id: session)

    started = client.post("/game-catalog/scrapes", json=input_data)
    polled = client.get(f"/game-catalog/scrapes/{session.id}")

    assert started.status_code == 202
    assert started.json()["status"] == "completed"
    assert started_config == {**input_data, "auto_scroll": True, "load_more": True, "load_more_selector": None}
    assert started.json()["url"] == input_data["url"]
    assert started.json()["title_selector"] == input_data["title_selector"]
    assert polled.status_code == 200
    assert polled.json()["titles"] == ["Lucky Star", "Moon Magic"]


def test_catalog_scrape_keeps_default_configuration_for_empty_request(
    client: TestClient, monkeypatch
) -> None:
    """Keep the original AllSpins configuration as the form's default."""
    session = game_catalog.GameCatalogScrapeSession(id="default-session")
    started_config: dict[str, str] = {}

    def start(**kwargs: str) -> game_catalog.GameCatalogScrapeSession:
        started_config.update(kwargs)
        return session

    monkeypatch.setattr(game_catalog.manager, "start", start)

    response = client.post("/game-catalog/scrapes")

    assert response.status_code == 202
    assert started_config == {
        "url": game_catalog.DEFAULT_URL,
        "games_container": game_catalog.DEFAULT_GAMES_CONTAINER,
        "game_item": game_catalog.DEFAULT_GAME_ITEM,
        "title_selector": game_catalog.DEFAULT_TITLE_SELECTOR,
        "auto_scroll": True,
        "load_more": True,
        "load_more_selector": None,
    }


@pytest.mark.parametrize(
    "url",
    ["", "ftp://example.test", "example.test", "https://user:pass@example.test"],
)
def test_catalog_scrape_rejects_invalid_urls(
    client: TestClient, url: str
) -> None:
    """Reject non-HTTP URLs and URLs containing credentials."""
    response = client.post("/game-catalog/scrapes", json={"url": url})

    assert response.status_code == 422


@pytest.fixture(autouse=True)
def _no_private_desktop(monkeypatch) -> None:
    """Keep tests from starting Xvfb on Linux hosts unless a test opts in."""
    monkeypatch.setattr(
        game_catalog,
        "start_network_capture_desktop",
        lambda **_kwargs: None,
    )
    monkeypatch.setattr(game_catalog, "chrome_windows", set)
    monkeypatch.setattr(
        game_catalog, "find_new_chrome_window", lambda _existing: None
    )


class FakeDesktop:
    """Stand-in for the private Xvfb + x11vnc desktop."""

    display = ":123"
    port = 5999

    def __init__(self) -> None:
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True


def test_scrape_launches_headed_chrome_on_private_desktop(monkeypatch) -> None:
    """Draw the extraction browser on its own mirrored desktop."""
    session = game_catalog.GameCatalogScrapeSession(
        id="desktop-session", status="running"
    )
    desktop = FakeDesktop()
    launches: list[dict[str, object]] = []
    ports_during_launch: list[int | None] = []
    browser = FakeBrowser(session, bottom_sequence=[True, True, True])

    class RecordingChromium:
        async def launch(self, **options: object) -> FakeBrowser:
            launches.append(options)
            ports_during_launch.append(session.desktop_port)
            return browser

    class RecordingPlaywright:
        chromium = RecordingChromium()

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

    def start_desktop(**kwargs: object) -> FakeDesktop:
        assert kwargs == {"set_display_env": False}
        return desktop

    monkeypatch.setattr(game_catalog, "start_network_capture_desktop", start_desktop)
    monkeypatch.setattr(game_catalog, "headless", lambda: True)
    monkeypatch.setattr(game_catalog, "viewport_size", lambda: (1440, 900))
    monkeypatch.setattr(
        game_catalog, "_is_public_http_url", lambda *_args: _allow_public_url()
    )
    monkeypatch.setattr(game_catalog, "async_playwright", RecordingPlaywright)

    asyncio.run(game_catalog.extract_page_text(session))

    assert launches[0]["headless"] is False
    assert launches[0]["env"]["DISPLAY"] == ":123"
    assert ports_during_launch == [5999]
    assert session.desktop_port is None
    assert desktop.stopped
    assert browser.closed


def test_scrape_continues_when_desktop_components_are_missing(
    monkeypatch,
) -> None:
    """A missing Xvfb/x11vnc only disables the live view."""
    session = game_catalog.GameCatalogScrapeSession(id="no-desktop")
    browser = FakeBrowser(session, bottom_sequence=[True, True, True])

    def fail(**_kwargs: object) -> None:
        raise RuntimeError("Missing desktop components: x11vnc.")

    monkeypatch.setattr(game_catalog, "start_network_capture_desktop", fail)
    monkeypatch.setattr(game_catalog, "headless", lambda: True)
    monkeypatch.setattr(game_catalog, "viewport_size", lambda: (1440, 900))
    monkeypatch.setattr(
        game_catalog, "_is_public_http_url", lambda *_args: _allow_public_url()
    )
    monkeypatch.setattr(
        game_catalog, "async_playwright", lambda: FakePlaywright(browser, True)
    )

    assert asyncio.run(game_catalog.extract_page_text(session)) == ["Lucky Star"]
    assert session.desktop_port is None


def test_desktop_is_only_available_while_extraction_runs() -> None:
    """Report the live view only for active runs with a desktop."""
    session = game_catalog.GameCatalogScrapeSession(
        id="live", status="running", desktop_port=5999
    )
    assert session.desktop_available
    session.status = "completed"
    assert not session.desktop_available


def test_desktop_websocket_rejects_extraction_without_live_view(
    client: TestClient,
) -> None:
    """Close the noVNC socket when there is no desktop to mirror."""
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect) as closed, client.websocket_connect(
        "/game-catalog/scrapes/missing/desktop", subprotocols=["binary"]
    ) as websocket:
        websocket.receive_bytes()
    assert closed.value.code == 4409


def test_scrape_mirrors_local_chrome_window_without_desktop(monkeypatch) -> None:
    """On Windows, expose the new headed Chrome window while extracting."""
    session = game_catalog.GameCatalogScrapeSession(id="local", status="running")
    browser = FakeBrowser(session, bottom_sequence=[True, True, True])
    seen: list[tuple[set[int], bool]] = []

    def find_window(existing: set[int]) -> int:
        seen.append((existing, session.window_available))
        return 4242

    monkeypatch.setattr(game_catalog, "chrome_windows", lambda: {1, 2})
    monkeypatch.setattr(game_catalog, "find_new_chrome_window", find_window)
    monkeypatch.setattr(game_catalog, "headless", lambda: False)
    monkeypatch.setattr(game_catalog, "viewport_size", lambda: (1440, 900))
    monkeypatch.setattr(
        game_catalog, "_is_public_http_url", lambda *_args: _allow_public_url()
    )
    monkeypatch.setattr(
        game_catalog, "async_playwright", lambda: FakePlaywright(browser, False)
    )
    original_goto = browser.page.goto
    handles_during_goto: list[int | None] = []

    async def goto(*args: object, **kwargs: object) -> object:
        handles_during_goto.append(session.window_handle)
        return await original_goto(*args, **kwargs)

    browser.page.goto = goto

    asyncio.run(game_catalog.extract_page_text(session))

    assert seen == [({1, 2}, False)]
    assert handles_during_goto == [4242]
    assert session.window_handle is None


def test_window_websocket_rejects_extraction_without_local_window(
    client: TestClient,
) -> None:
    """Close the frame socket when no local window is being mirrored."""
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect) as closed, client.websocket_connect(
        "/game-catalog/scrapes/missing/window"
    ) as websocket:
        websocket.receive_bytes()
    assert closed.value.code == 4409


def test_scrape_keeps_discovering_until_stop_is_pressed(monkeypatch) -> None:
    """Never finish on its own; collect new values as they load."""
    session = game_catalog.GameCatalogScrapeSession(id="endless")
    # Always at the bottom with no new items: the old code stopped here.
    browser = FakeBrowser(session, bottom_sequence=[True])
    browser.page.stop_after_scrolls = 25
    page = browser.page
    original_evaluate = page.evaluate

    async def evaluate(expression: str, arg: dict[str, object] | None = None):
        if (
            expression == game_catalog.COLLECT_TITLES_SCRIPT
            and page.scroll_calls == 10
        ):
            page.values = ["Lucky Star", "Moon Magic", "Lucky Star"]
        return await original_evaluate(expression, arg)

    page.evaluate = evaluate
    monkeypatch.setattr(game_catalog, "headless", lambda: True)
    monkeypatch.setattr(game_catalog, "viewport_size", lambda: (1440, 900))
    monkeypatch.setattr(
        game_catalog, "_is_public_http_url", lambda *_args: _allow_public_url()
    )
    monkeypatch.setattr(
        game_catalog, "async_playwright", lambda: FakePlaywright(browser, True)
    )

    titles = asyncio.run(game_catalog.extract_page_text(session))

    assert page.scroll_calls == 25
    assert titles == ["Lucky Star", "Moon Magic"]
    assert browser.closed


def test_stop_before_any_value_reports_failure(monkeypatch) -> None:
    session = game_catalog.GameCatalogScrapeSession(id="empty")
    browser = FakeBrowser(session, bottom_sequence=[True, True])
    browser.page.values = []
    monkeypatch.setattr(game_catalog, "headless", lambda: True)
    monkeypatch.setattr(game_catalog, "viewport_size", lambda: (1440, 900))
    monkeypatch.setattr(
        game_catalog, "_is_public_http_url", lambda *_args: _allow_public_url()
    )
    monkeypatch.setattr(
        game_catalog, "async_playwright", lambda: FakePlaywright(browser, True)
    )

    with pytest.raises(RuntimeError, match="Stopped before any values"):
        asyncio.run(game_catalog.extract_page_text(session))


def test_manager_stop_completes_with_collected_values(monkeypatch) -> None:
    """Stop ends the run as completed and keeps what was found."""

    async def endless(session: game_catalog.GameCatalogScrapeSession) -> list[str]:
        session.titles.append("Lucky Star")
        while not session.stop_requested.is_set():
            await asyncio.sleep(0.01)
        return session.titles

    monkeypatch.setattr(game_catalog, "extract_page_text", endless)
    manager = game_catalog.GameCatalogScrapeManager(use_worker_processes=False)

    async def run() -> game_catalog.GameCatalogScrapeSession:
        session = manager.start()
        await asyncio.sleep(0.05)
        assert session.status == "running"
        assert session.titles == ["Lucky Star"]
        await manager.stop(session.id)
        return session

    session = asyncio.run(run())

    assert session.status == "completed"
    assert session.titles == ["Lucky Star"]


def test_manager_limits_parallel_extractions_to_fifty(monkeypatch) -> None:
    """Allow 50 concurrent runs, like network capture, and reject the 51st."""

    async def endless(session: game_catalog.GameCatalogScrapeSession) -> list[str]:
        session.titles.append(session.url)
        while not session.stop_requested.is_set():
            await asyncio.sleep(0.01)
        return session.titles

    monkeypatch.setattr(game_catalog, "extract_page_text", endless)
    manager = game_catalog.GameCatalogScrapeManager(use_worker_processes=False)

    async def run() -> list[game_catalog.GameCatalogScrapeSession]:
        sessions = [
            manager.start(url=f"https://example.test/{index}")
            for index in range(game_catalog.MAX_ACTIVE_EXTRACTIONS)
        ]
        with pytest.raises(HTTPException) as error:
            manager.start()
        assert error.value.status_code == 409
        await asyncio.sleep(0.05)
        assert len(manager.list_sessions()) == game_catalog.MAX_ACTIVE_EXTRACTIONS
        await manager.stop(sessions[0].id)
        # A finished run frees a slot.
        sessions.append(manager.start(url="https://example.test/extra"))
        await manager.shutdown()
        return sessions

    sessions = asyncio.run(run())

    assert sessions[0].status == "completed"
    assert all(session.status == "completed" for session in sessions)
    assert sessions[3].titles == ["https://example.test/3"]


def test_worker_streams_new_values_and_obeys_stop(monkeypatch) -> None:
    """The worker entry point sends deltas and finishes on a stop message."""
    import multiprocessing
    import threading

    async def endless(session: game_catalog.GameCatalogScrapeSession) -> list[str]:
        session.titles.extend(["Lucky Star", "Moon Magic"])
        session.window_handle = 77
        while not session.stop_requested.is_set():
            await asyncio.sleep(0.01)
        session.titles.append("Last One")
        session.window_handle = None
        return session.titles

    monkeypatch.setattr(game_catalog, "extract_page_text", endless)
    monkeypatch.setattr(game_catalog, "WORKER_UPDATE_SECONDS", 0.05)
    parent, child = multiprocessing.Pipe(duplex=True)
    worker = threading.Thread(
        target=game_catalog._extraction_worker,
        args=("w1", "https://example.test", "#list", ".item", "p", True, child),
    )
    worker.start()

    mirror = game_catalog.GameCatalogScrapeSession(id="w1")
    saw_window = False
    while mirror.status != "completed":
        assert parent.poll(5), "worker stopped sending updates"
        message = parent.recv()
        game_catalog._apply_worker_update(mirror, message)
        if mirror.window_handle == 77 and not saw_window:
            saw_window = True
            parent.send({"type": "stop"})
    worker.join(5)

    assert saw_window
    assert mirror.titles == ["Lucky Star", "Moon Magic", "Last One"]
    assert mirror.window_handle is None
    assert mirror.finished_at is not None


def test_list_route_returns_summaries_without_values(
    client: TestClient, monkeypatch
) -> None:
    session = game_catalog.GameCatalogScrapeSession(
        id="listed", status="running", titles=["a", "b", "c"]
    )
    monkeypatch.setattr(game_catalog.manager, "list_sessions", lambda: [session])

    response = client.get("/game-catalog/scrapes")

    assert response.status_code == 200
    body = response.json()
    assert body[0]["id"] == "listed"
    assert body[0]["value_count"] == 3
    assert "titles" not in body[0]


def test_scrape_waits_for_container_and_explains_redirect(monkeypatch) -> None:
    """A missing container is a warning, not a failure, until it appears."""
    session = game_catalog.GameCatalogScrapeSession(
        id="late", url="https://mirror.example.test/en/games/slots"
    )
    session.__dict__["_fake_missing_container"] = {"remaining": 3}
    browser = FakeBrowser(session, bottom_sequence=[True, True, True])
    browser.page.url = "https://example.test/"
    warnings: list[str | None] = []
    original_title = browser.page.title

    async def title() -> str:
        warnings.append(session.warning)
        return await original_title()

    browser.page.title = title
    monkeypatch.setattr(game_catalog, "headless", lambda: True)
    monkeypatch.setattr(game_catalog, "viewport_size", lambda: (1440, 900))
    monkeypatch.setattr(
        game_catalog, "_is_public_http_url", lambda *_args: _allow_public_url()
    )
    monkeypatch.setattr(
        game_catalog, "async_playwright", lambda: FakePlaywright(browser, True)
    )

    assert asyncio.run(game_catalog.extract_page_text(session)) == ["Lucky Star"]
    assert session.warning is None


def test_scrape_stopped_while_waiting_for_container(monkeypatch) -> None:
    session = game_catalog.GameCatalogScrapeSession(
        id="never", url="https://mirror.example.test/en/games/slots"
    )
    session.__dict__["_fake_missing_container"] = {"remaining": 2, "stop": True}
    browser = FakeBrowser(session)
    browser.page.url = "https://example.test/"
    monkeypatch.setattr(game_catalog, "headless", lambda: True)
    monkeypatch.setattr(game_catalog, "viewport_size", lambda: (1440, 900))
    monkeypatch.setattr(
        game_catalog, "_is_public_http_url", lambda *_args: _allow_public_url()
    )
    monkeypatch.setattr(
        game_catalog, "async_playwright", lambda: FakePlaywright(browser, True)
    )

    with pytest.raises(RuntimeError, match="redirected to example.test/"):
        asyncio.run(game_catalog.extract_page_text(session))
    assert "Waiting for the container" in (session.warning or "")


def test_manual_scrolling_collects_without_scrolling(monkeypatch) -> None:
    """With auto-scroll off, keep collecting values but never scroll."""
    session = game_catalog.GameCatalogScrapeSession(id="manual", auto_scroll=False)
    browser = FakeBrowser(session)
    page = browser.page
    collects = 0
    original_evaluate = page.evaluate

    async def evaluate(expression: str, arg: dict[str, object] | None = None):
        nonlocal collects
        if expression == game_catalog.COLLECT_TITLES_SCRIPT:
            collects += 1
            if collects == 3:
                page.values = ["Lucky Star", "Scrolled By Hand"]
            if collects == 5:
                session.stop_requested.set()
        return await original_evaluate(expression, arg)

    page.evaluate = evaluate
    monkeypatch.setattr(game_catalog, "headless", lambda: True)
    monkeypatch.setattr(game_catalog, "viewport_size", lambda: (1440, 900))
    monkeypatch.setattr(
        game_catalog, "_is_public_http_url", lambda *_args: _allow_public_url()
    )
    monkeypatch.setattr(
        game_catalog, "async_playwright", lambda: FakePlaywright(browser, True)
    )

    titles = asyncio.run(game_catalog.extract_page_text(session))

    assert page.scroll_calls == 0
    assert titles == ["Lucky Star", "Scrolled By Hand"]


def test_auto_scroll_toggle_route(client: TestClient, monkeypatch) -> None:
    manager = game_catalog.GameCatalogScrapeManager(use_worker_processes=False)
    running = game_catalog.GameCatalogScrapeSession(id="run", status="running")
    done = game_catalog.GameCatalogScrapeSession(id="done", status="completed")
    manager._sessions = {"run": running, "done": done}
    monkeypatch.setattr(game_catalog, "manager", manager)
    from app.routers import game_catalog as router_module

    monkeypatch.setattr(router_module, "manager", manager)

    off = client.patch("/game-catalog/scrapes/run", json={"auto_scroll": False})
    finished = client.patch(
        "/game-catalog/scrapes/done", json={"auto_scroll": False}
    )

    assert off.status_code == 200
    assert off.json()["auto_scroll"] is False
    assert running.auto_scroll is False
    assert finished.status_code == 409


class _FakeLocator:
    """Locator stub whose count comes from a selector-path table."""

    def __init__(self, counts: dict[str, int], selector: str) -> None:
        self.counts = counts
        self.selector = selector

    def locator(self, selector: str) -> "_FakeLocator":
        return _FakeLocator(self.counts, f"{self.selector} >> {selector}")

    async def count(self) -> int:
        return self.counts.get(self.selector, 0)


class _FakeSelectorPage:
    def __init__(self, counts: dict[str, int]) -> None:
        self.counts = counts

    def locator(self, selector: str) -> _FakeLocator:
        return _FakeLocator(self.counts, selector)


def test_relaxed_container_follows_dropped_modifier_class() -> None:
    """Follow a list whose modifier class was removed after loading more."""
    session = game_catalog.GameCatalogScrapeSession(
        id="relax",
        games_container="div.grid-games.grid-games--bot-gradient",
        game_item="a.thumbnail-game-link",
    )
    page = _FakeSelectorPage(
        {"div.grid-games": 1, "div.grid-games >> a.thumbnail-game-link": 48}
    )

    assert (
        asyncio.run(game_catalog._relaxed_container(page, session))
        == "div.grid-games"
    )


def test_relaxed_container_rejects_ambiguous_or_empty_matches() -> None:
    """Never guess: skip ambiguous, empty, or complex selectors."""
    session = game_catalog.GameCatalogScrapeSession(
        id="relax", games_container="div.list.list--a", game_item=".card"
    )
    ambiguous = _FakeSelectorPage({"div.list": 2, "div": 9})
    empty = _FakeSelectorPage({"div.list": 1, "div": 1})
    complex_selector = game_catalog.GameCatalogScrapeSession(
        id="x", games_container="main > div.list", game_item=".card"
    )

    assert asyncio.run(game_catalog._relaxed_container(ambiguous, session)) is None
    assert asyncio.run(game_catalog._relaxed_container(empty, session)) is None
    assert (
        asyncio.run(
            game_catalog._relaxed_container(_FakeSelectorPage({}), complex_selector)
        )
        is None
    )


def test_live_view_wheel_scrolls_page_through_playwright() -> None:
    """Wheel input from the live view is replayed as a page mouse wheel."""
    session = game_catalog.GameCatalogScrapeSession(id="wheel", status="running")
    manager = game_catalog.GameCatalogScrapeManager(use_worker_processes=False)
    manager._sessions = {"wheel": session}
    actions: list[tuple[str, float, float]] = []

    class Mouse:
        async def move(self, x: float, y: float) -> None:
            actions.append(("move", x, y))

        async def wheel(self, delta_x: float, delta_y: float) -> None:
            actions.append(("wheel", delta_x, delta_y))

    class Page:
        mouse = Mouse()

    assert manager.scroll_page("wheel", 0.5, 0.25, 0, 300)
    assert not manager.scroll_page("missing", 0.5, 0.5, 0, 300)

    async def run() -> None:
        forwarder = asyncio.create_task(
            game_catalog._forward_wheel_events(Page(), session, 1440, 900)
        )
        await asyncio.sleep(0.2)
        forwarder.cancel()
        await asyncio.gather(forwarder, return_exceptions=True)

    asyncio.run(run())

    assert actions == [("move", 720.0, 225.0), ("wheel", 0, 300)]


def test_desktop_screen_fits_browser_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """The private desktop is the viewport plus room for Chrome's UI."""
    from app.services.browser import DESKTOP_LAUNCH_ARGS, desktop_screen_size

    monkeypatch.setenv("CAPTURE_VIEWPORT", "1024x768")
    monkeypatch.delenv("DESKTOP_BROWSER_UI_HEIGHT", raising=False)
    assert desktop_screen_size() == (1024, 878)
    monkeypatch.setenv("DESKTOP_BROWSER_UI_HEIGHT", "90")
    assert desktop_screen_size() == (1024, 858)
    assert "--window-position=0,0" in DESKTOP_LAUNCH_ARGS


def test_load_more_uses_custom_selector_and_can_be_disabled() -> None:
    """The run clicks the configured button, and never when switched off."""
    session = game_catalog.GameCatalogScrapeSession(
        id="more", load_more_selector="button.js-more"
    )
    page = FakePage(session, 200, "Catalog", [True])

    assert not asyncio.run(
        game_catalog._click_load_more(page, session, scroll_into_view=False)
    )
    assert page.load_more_args == [
        {
            "containerSelector": session.games_container,
            "buttonSelector": "button.js-more",
            "scrollIntoView": False,
        }
    ]


def test_load_more_option_can_change_while_running() -> None:
    session = game_catalog.GameCatalogScrapeSession(id="opts", status="running")
    manager = game_catalog.GameCatalogScrapeManager(use_worker_processes=False)
    manager._sessions = {"opts": session}

    manager.set_options("opts", load_more=False)
    assert session.load_more is False
    assert session.auto_scroll is True
    manager.set_options("opts", auto_scroll=False)
    assert session.load_more is False
    assert session.auto_scroll is False


def test_browser_loss_is_explained_and_values_kept() -> None:
    """A dead Chrome gives a plain reason instead of a Playwright error."""
    closed = RuntimeError("Page.evaluate: Target page, context or browser has been closed")
    session = game_catalog.GameCatalogScrapeSession(id="lost", titles=["A", "B"])

    session.browser_lost = "browser_exited"
    message = game_catalog._browser_loss_message(session, closed)
    assert message is not None
    assert "out of memory" in message
    assert "2 values" in message

    session.browser_lost = "page_closed"
    assert "closed" in game_catalog._browser_loss_message(session, closed)

    other = game_catalog.GameCatalogScrapeSession(id="other")
    assert game_catalog._browser_loss_message(other, ValueError("bad selector")) is None


def test_max_active_extractions_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_ACTIVE_EXTRACTIONS", "5")
    assert game_catalog._max_active_extractions() == 5
    monkeypatch.setenv("MAX_ACTIVE_EXTRACTIONS", "500")
    assert game_catalog._max_active_extractions() == 50
    monkeypatch.setenv("MAX_ACTIVE_EXTRACTIONS", "nope")
    assert game_catalog._max_active_extractions() == 50
