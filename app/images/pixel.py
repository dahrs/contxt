"""Turns a generated image into crisp, small pixel art: a coarse pixel grid and a limited palette,
stored small and scaled up by the browser without smoothing."""

from __future__ import annotations

import io

from PIL import Image

# Pixels per side of the stored image, and the palette size.
GRID = 128
_COLORS = 48


def to_pixel_art(raw: bytes) -> bytes:
    """PNG bytes: `raw` (any image format Pillow reads) cropped square, averaged down to GRID x GRID
    and reduced to a small palette."""
    with Image.open(io.BytesIO(raw)) as image:
        rgb = image.convert("RGB")
    side = min(rgb.size)
    left, top = (rgb.width - side) // 2, (rgb.height - side) // 2
    square = rgb.crop((left, top, left + side, top + side))
    small = square.resize((GRID, GRID), Image.Resampling.BOX)
    quantized = small.quantize(colors=_COLORS, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    out = io.BytesIO()
    quantized.save(out, format="PNG", optimize=True)
    return out.getvalue()
