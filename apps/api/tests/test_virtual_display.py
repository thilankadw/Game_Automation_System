"""Tests for the Xvfb virtual display helper."""

import os
from collections.abc import Iterator

import pytest

from app.services import virtual_display


@pytest.fixture(autouse=True)
def reset_display_state(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[None]:
    """Keep the module's process state isolated between tests."""
    virtual_display._process = None
    virtual_display._display_number = None
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("BROWSER_HEADLESS", raising=False)
    yield
    virtual_display._process = None
    virtual_display._display_number = None


def test_uses_an_existing_display(monkeypatch: pytest.MonkeyPatch) -> None:
    """A host that already has an X server is left untouched."""
    monkeypatch.setattr(virtual_display.sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":0")

    assert virtual_display.ensure_virtual_display() is True


def test_does_not_start_xvfb_on_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Local Windows development uses its desktop without a virtual display."""
    monkeypatch.setattr(virtual_display.sys, "platform", "win32")
    monkeypatch.setattr(
        virtual_display.shutil,
        "which",
        lambda _: pytest.fail("Windows must not look for Xvfb"),
    )

    assert virtual_display.ensure_virtual_display() is False


def test_skips_xvfb_when_headless_is_requested(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BROWSER_HEADLESS keeps the previous headless behavior."""
    monkeypatch.setattr(virtual_display.sys, "platform", "linux")
    monkeypatch.setenv("BROWSER_HEADLESS", "true")

    assert virtual_display.ensure_virtual_display() is False


def test_reports_missing_xvfb(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the Xvfb binary the API falls back to headless Chrome."""
    monkeypatch.setattr(virtual_display.sys, "platform", "linux")
    monkeypatch.setattr(virtual_display.shutil, "which", lambda _: None)

    assert virtual_display.ensure_virtual_display() is False


def test_starts_xvfb_and_sets_display(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A successful launch exports DISPLAY for Playwright and Chrome."""
    class FakeProcess:
        """Minimal stand-in for the Xvfb subprocess."""

        returncode = None
        terminated = False

        def poll(self) -> None:
            return None

        def terminate(self) -> None:
            self.terminated = True

        def wait(self, timeout: float | None = None) -> int:
            return 0

    process = FakeProcess()
    monkeypatch.setattr(virtual_display.sys, "platform", "linux")
    monkeypatch.setattr(
        virtual_display.shutil, "which", lambda _: "/usr/bin/Xvfb"
    )
    monkeypatch.setattr(virtual_display, "_find_free_display", lambda: 99)
    monkeypatch.setattr(
        virtual_display, "_start_xvfb", lambda *_: process
    )

    assert virtual_display.ensure_virtual_display() is True
    assert os.environ["DISPLAY"] == ":99"

    virtual_display.stop_virtual_display()
    assert process.terminated is True
    assert "DISPLAY" not in os.environ


def test_screen_size_fits_a_large_capture_viewport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Xvfb is sized to the configured capture viewport when it is larger."""
    monkeypatch.setenv("CAPTURE_VIEWPORT", "2560x1440")

    assert virtual_display._screen_size() == "2560x1440x24"
