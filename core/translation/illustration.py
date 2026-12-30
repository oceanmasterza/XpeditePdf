"""Create an opaque RGB reference of the current visible page, including marks."""

from io import BytesIO
from math import isfinite, sqrt

import pymupdf as pdf
from PIL import Image

from ..engine import guard
from ..ink import require_raster


def render(page, cancel):
    guard(cancel)
    require_raster(page)
    size = page.rect
    if not all(isfinite(n) and 0 < n <= 2_000_000 for n in (size.width, size.height)):
        raise ValueError("Cannot illustrate this page size. Choose the text-only export.")
    scale = min(2, 2400 / max(size.width, size.height), sqrt(3_000_000 / size.get_area()))
    pixmap = page.get_pixmap(
        matrix=pdf.Matrix(scale, scale), colorspace=pdf.csRGB, alpha=False, annots=True
    )
    guard(cancel)
    width, height = pixmap.width, pixmap.height
    if not (0 < width <= 2400 and 0 < height <= 2400 and pixmap.stride == width * 3):
        raise ValueError("Unexpected preview size. Choose the text-only export.")
    png = pixmap.tobytes("png")
    guard(cancel)
    # Only embed pixels from our own renderer. Verify the encoded image with
    # an independent decoder while the native pixmap is still alive.
    with Image.open(BytesIO(png), formats=("PNG",)) as check:
        if check.size != (width, height) or check.mode != "RGB":
            raise ValueError("The page preview changed format.")
        check.load()
        with memoryview(pixmap.samples_mv) as samples:
            for start in range(0, height, 64):
                guard(cancel)
                end = min(start + 64, height)
                with check.crop((0, start, width, end)) as strip:
                    if strip.tobytes() != samples[start * pixmap.stride : end * pixmap.stride]:
                        raise ValueError("The page preview failed its pixel check.")
    guard(cancel)
    return width, height, png
