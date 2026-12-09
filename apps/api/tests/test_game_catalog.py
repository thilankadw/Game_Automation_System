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
        assert timeout == 20_000


class FakeResponse:
    """Expose the response status returned by page navigation."""

    def __init__(self, status: int) -> None:
        self.status = status


class FakePage:
    """Mimic the browser page and its fixed catalog content."""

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
    ) -> dict[str, bool | str] | list[str]:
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
    ) -> FakeContext:
        assert viewport == {"width": 1440, "height": 900}
        assert device_scale_factor == 1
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


def test_scrape_reports_upstream_cloudflare_block(monkeypatch) -> None:
    """Fail fast and log upstream details when the API host is blocked."""
    session = game_catalog.GameCatalogScrapeSession(id="blocked-session")
    browser = FakeBrowser(session, 403, "Attention Required! | Cloudflare")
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
    with pytest.raises(RuntimeError, match="HTTP 403 \\(Cloudflare access block\\)"):
        asyncio.run(game_catalog.extract_page_text(session))

    assert browser.closed
    assert len(warnings) == 1
    assert "status=%s" in warnings[0][0]
    assert 403 in warnings[0][1]
    assert "Attention Required! | Cloudflare" in warnings[0][1]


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
    """Store a scrape result and reject overlapping jobs."""

    async def fake_scrape(
        session: game_catalog.GameCatalogScrapeSession,
    ) -> list[str]:
        session.loaded_games = 2
        return ["Lucky Star", "Moon Magic"]

    monkeypatch.setattr(game_catalog, "extract_page_text", fake_scrape)
    manager = game_catalog.GameCatalogScrapeManager()

    async def run() -> game_catalog.GameCatalogScrapeSession:
        session = manager.start()
        with pytest.raises(HTTPException) as error:
            manager.start()
        assert error.value.status_code == 409
        assert session.task is not None
        await session.task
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
    assert started_config == input_data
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
    manager = game_catalog.GameCatalogScrapeManager()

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
