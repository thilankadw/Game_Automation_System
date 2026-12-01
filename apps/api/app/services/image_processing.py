"""Screenshot image helpers.

Captured frames are written exactly as the browser rendered them so operators
can review the original game colors.
"""

from __future__ import annotations

from pathlib import Path


def save_color_png(path: Path, png_bytes: bytes) -> None:
    """Write a browser PNG screenshot to disk without altering its colors.

    Args:
        path: Destination path for the PNG.
        png_bytes: Raw PNG bytes returned by the browser.
    """
    path.write_bytes(png_bytes)
