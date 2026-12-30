"""Known-angle owner sample with two pages sharing one scanned image."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pymupdf as pdf
import reportlab
from PIL import Image, ImageDraw, ImageFont

PAPER = (432, 576)
TILT = 2.5  # Counterclockwise ink. The Editor should suggest a clockwise turn.
EDGES = ((12, 12), (1068, 12), (1068, 1428), (12, 1428))


def printout(*, rows=19, ink=18):
    image = Image.new("L", (1080, 1440), 255)
    pen = ImageDraw.Draw(image)
    font = ImageFont.truetype(str(Path(reportlab.__file__).parent / "fonts/Vera.ttf"), 26)
    lines = (
        "North pier records and equipment for the next field review",
        "Inspect each channel before the vessel departs the dock.",
        "Depth readings over six hours confirmed sufficient clearance.",
        "Invoice ref WT-52180 includes reference to Harbour Light 124.",
    )
    for i in range(rows):
        pen.text((96, 128 + i * 64), lines[i % len(lines)], fill=ink, font=font)
    return image


def fixture(path):
    """Two views of one shared image. Only page one should change."""
    image = printout().convert("RGB")
    pen = ImageDraw.Draw(image)
    for x in (100, 980):
        pen.rectangle((x - 9, 63, x + 9, 81), fill="red")
    image = image.rotate(TILT, Image.Resampling.BICUBIC, fillcolor="white")
    pen = ImageDraw.Draw(image)
    # Add corner targets *after* simulating the skewed text on the scanner.
    for x, y in EDGES:
        pen.rectangle((x - 8, y - 8, x + 8, y + 8), fill="blue")
    png = BytesIO()
    image.save(png, format="PNG")
    with pdf.open() as doc:
        page = doc.new_page(width=PAPER[0], height=PAPER[1])
        ref = page.insert_image(page.rect, stream=png.getvalue())
        page = doc.new_page(width=PAPER[0], height=PAPER[1])
        page.insert_image(page.rect, xref=ref)
        page.set_rotation(90)
        doc.save(path, deflate=True, no_new_id=True)
    return sha256(image.tobytes()).hexdigest()
