"""Tests for the local Windows Chrome window mirror helpers."""

import sys

import pytest

from app.services import local_window


def test_make_lparam_packs_signed_coordinates() -> None:
    """Negative client coordinates must wrap like MAKELPARAM."""
    assert local_window._make_lparam(10, 20) == (20 << 16) | 10
    assert local_window._make_lparam(-1, 0) == 0xFFFF


@pytest.mark.skipif(sys.platform == "win32", reason="Non-Windows behaviour.")
def test_helpers_are_noops_off_windows() -> None:
    assert local_window.chrome_windows() == set()
    assert local_window.capture_window_jpeg(1) is None
    assert not local_window.send_window_input(1, "click", x=0.5, y=0.5)


@pytest.mark.skipif(sys.platform != "win32", reason="Needs the Win32 API.")
def test_input_to_closed_window_is_rejected() -> None:
    assert not local_window.send_window_input(0, "click", x=0.5, y=0.5)
    assert local_window.capture_window_jpeg(0) is None
