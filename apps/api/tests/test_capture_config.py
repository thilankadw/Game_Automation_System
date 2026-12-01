"""Tests for the capture configuration endpoint."""

from fastapi.testclient import TestClient

from app.services import browser
from app.services.browser import viewport_size

URL = "/capture-config"


def test_capture_config_matches_browser_settings(client: TestClient) -> None:
    """The endpoint reports the viewport shared with screenshot capture."""
    response = client.get(URL)

    assert response.status_code == 200
    body = response.json()
    width, height = viewport_size()
    assert body["width"] == width
    assert body["height"] == height
    assert isinstance(body["headless"], bool)


def test_capture_config_honors_fixed_viewport(
    client: TestClient, monkeypatch
) -> None:
    """CAPTURE_VIEWPORT pins the size used by the frontend ROI editor."""
    monkeypatch.setenv("CAPTURE_VIEWPORT", "1280x720")

    body = client.get(URL).json()

    assert body["width"] == 1280
    assert body["height"] == 720


def test_capture_config_honors_headless_flag(
    client: TestClient, monkeypatch
) -> None:
    """BROWSER_HEADLESS switches screenshot capture to a hidden browser."""
    monkeypatch.setenv("BROWSER_HEADLESS", "true")

    body = client.get(URL).json()

    assert body["headless"] is True


def test_headless_defaults_on_linux_without_display(monkeypatch) -> None:
    """A headless Linux host cannot show a window, so capture goes headless."""
    monkeypatch.delenv("BROWSER_HEADLESS", raising=False)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.setattr(browser.sys, "platform", "linux")

    assert browser.headless() is True


def test_headless_can_be_forced_off_for_xvfb(monkeypatch) -> None:
    """A server with a virtual display can still run a headed browser."""
    monkeypatch.setenv("BROWSER_HEADLESS", "false")
    monkeypatch.setattr(browser.sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":99")

    assert browser.headless() is False


def test_headless_defaults_to_visible_on_windows(monkeypatch) -> None:
    """The local capture browser is headed when no override is configured."""
    monkeypatch.delenv("BROWSER_HEADLESS", raising=False)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.setattr(browser.sys, "platform", "win32")

    assert browser.headless() is False
