"""Tests for screenshot image processing."""

from io import BytesIO
from pathlib import Path

from PIL import Image

from app.services.image_processing import save_color_png


def _png_bytes(image: Image.Image) -> bytes:
    """Encode an image as PNG bytes."""
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_save_color_png_preserves_original_colors(tmp_path: Path) -> None:
    """A saved screenshot keeps the colors rendered by the browser."""
    image = Image.new("RGB", (40, 20), (20, 20, 30))
    image.paste((240, 230, 200), (10, 5, 30, 15))
    path = tmp_path / "capture.png"

    save_color_png(path, _png_bytes(image))

    with Image.open(path) as result:
        assert result.mode == "RGB"
        assert result.getpixel((0, 0)) == (20, 20, 30)
        assert result.getpixel((20, 10)) == (240, 230, 200)
