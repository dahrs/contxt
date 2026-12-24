from __future__ import annotations

import io

from PIL import Image

from app.images.pixel import GRID, to_pixel_art
from test.images_support import fake_image_bytes


def test__to_pixel_art_makes_a_small_square_png_with_a_limited_palette() -> None:
    out = io.BytesIO()
    Image.new("RGB", (640, 480), (10, 120, 200)).save(out, format="JPEG")

    result = Image.open(io.BytesIO(to_pixel_art(out.getvalue())))

    assert (result.format, result.size, result.mode) == ("PNG", (GRID, GRID), "P")


def test__to_pixel_art_output_is_much_smaller_than_the_input() -> None:
    raw = fake_image_bytes()
    assert len(to_pixel_art(raw)) < len(raw)
