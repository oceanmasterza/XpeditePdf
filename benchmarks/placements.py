"""Create a two-page inspection report with one shared image in three positions."""

import argparse
from functools import cache
from io import BytesIO
from math import exp, sin
from pathlib import Path

from PIL import Image, ImageDraw
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

WIDTH, HEIGHT = 612, 792
# (page, left, top, right, bottom) in the reader's logical PDF coordinates.
SLOTS = ((0, 48, 204, 296, 359), (0, 316, 204, 564, 359), (1, 48, 204, 296, 359))
INK, MUTED, TEAL = "#132d3e", "#486475", "#006d6d"
PALE, RULE, HOT = "#e8f5f2", "#d1dfe3", "#cc5727"


@cache
def scan(after):
    """Draw a synthetic thermal sensor array at exactly two pixels per point."""
    image = Image.new("RGB", (496, 310))
    palette = [
        (8, 15, 44),
        (49, 30, 112),
        (98, 51, 158),
        (177, 50, 140),
        (234, 76, 71),
        (252, 143, 38),
        (255, 218, 69),
        (255, 254, 224),
    ]
    if after:
        palette = [
            (5, 21, 47),
            (9, 48, 90),
            (4, 85, 116),
            (14, 132, 148),
            (34, 173, 165),
            (69, 204, 185),
            (144, 232, 196),
            (221, 247, 232),
        ]
    colors = []
    for a, b in zip(palette, palette[1:]):
        for k in range(64):
            colors.append(tuple(round(x + (y - x) * k / 64) for x, y in zip(a, b)))
    pixels = image.load()
    cx, cy = 290, 110
    for y in range(image.height):
        for x in range(image.width):
            # Cells, bus bars and a local hot spot at one connector.
            u, v = (x - 15) % 112, (y - 13) % 144
            value = 16
            if 15 <= x < 463 and 13 <= y < 301:
                value = 180 if after else 100
                value += 11 * sin(x / 37) + 9 * sin(y / 35) + 6 * sin((x + y) / 12)
                if u < 5 or v < 5:
                    value = 23
                elif (u - 5) % 18 < 2 or (v - 5) % 23 < 2:
                    value -= 28
                elif (u - 8) % 9 == 0:
                    value += 16
                d = ((x - cx) / 46) ** 2 + ((y - cy) / 34) ** 2
                value += (31 if after else 250) * exp(-d) + (12 if after else 145) * exp(-d / 6)
            pixels[x, y] = colors[min(len(colors) - 1, max(0, round(value)))]
    draw = ImageDraw.Draw(image)
    for k in range(192):
        draw.line((474, 59 + k, 481, 59 + k), fill=colors[-1 - k * len(colors) // 192])
    for radius, color, stroke in ((14, INK, 4), (14, "white", 2)):
        draw.ellipse(
            (cx - radius, cy - radius, cx + radius, cy + radius), outline=color, width=stroke
        )
        for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1)):
            draw.line(
                (cx + dx * 9, cy + dy * 9, cx + dx * 24, cy + dy * 24), fill=color, width=stroke
            )
    stream = BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


def report():
    buffer = BytesIO()
    pdf = Canvas(buffer, pagesize=(WIDTH, HEIGHT), invariant=True, pageCompression=1)
    pdf.setTitle("Thermal inspection | Array 04")
    pdf.setAuthor("Helio Field Services | Synthetic sample")
    pdf.setSubject("Inspection TH-024, archived intake and service follow-up")
    shared = ImageReader(BytesIO(scan(False)))

    def text(x, y, value, size=10, color=INK, bold=False, right=False):
        pdf.setFillColor(HexColor(color))
        pdf.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        writer = pdf.drawRightString if right else pdf.drawString
        writer(x, HEIGHT - y, value)

    def rect(x, y, w, h, color):
        pdf.setFillColor(HexColor(color))
        pdf.rect(x, HEIGHT - y - h, w, h, stroke=0, fill=1)

    def line(x, y, right, bottom, color=RULE, width=0.7):
        pdf.setStrokeColor(HexColor(color))
        pdf.setLineWidth(width)
        pdf.line(x, HEIGHT - y, right, HEIGHT - bottom)

    def frame(page, key, title, subtitle):
        pdf.bookmarkPage(key)
        pdf.addOutlineEntry(title, key)
        for i, h in enumerate((9, 16, 22)):
            rect(48 + 6 * i, 49 - h, 4, h, TEAL)
        text(74, 47, "HELIO    /    FIELD SERVICES", 10, INK, True)
        text(564, 47, "TH-024     |     ARRAY 04", 10, MUTED, True, right=True)
        line(48, 67, 564, 67)
        text(48, 114, title, 32, INK, True)
        text(49, 138, subtitle, 11, MUTED)
        line(48, 732, 564, 732)
        text(48, 753, "SYNTHETIC INSPECTION RECORD     /     DEMONSTRATION ONLY", 8, MUTED, True)
        text(564, 753, f"0{page}   /   02", 10, INK, True, right=True)

    def photo(slot, title, caption):
        _, x, y, right, bottom = SLOTS[slot]
        rect(x, y - 37, 21, 21, TEAL)
        text(x + 6, y - 22, "ABC"[slot], 11, "#ffffff", True)
        text(x + 30, y - 22, title, 13, INK, True)
        pdf.drawImage(shared, x, HEIGHT - bottom, right - x, bottom - y)
        text(x, bottom + 20, caption, 9, MUTED)

    def note(title, description, link, target):
        rect(48, 617, 516, 86, PALE)
        rect(48, 617, 3, 86, TEAL)
        text(64, 640, title, 12, TEAL, True)
        text(64, 659, description)
        text(64, 683, link, 10, TEAL, True)
        pdf.linkRect("", target, (64, HEIGHT - 688, 224, HEIGHT - 672), thickness=0)

    frame(1, "survey", "Thermal inspection", "West field    /    Inverter row 07    /    Module C4")
    photo(0, "Intake scan", "12 May 2026     /     Reference image")
    photo(1, "Follow-up scan", "14 May 2026     /     Service visit")
    text(48, 429, "Measured temperatures", 17, INK, True)
    rect(48, 447, 516, 28, INK)
    for x, label in ((60, "MEASUREMENT"), (372, "INTAKE"), (472, "FOLLOW-UP"), (552, "CHANGE")):
        text(x, 465, label, 8, "#ffffff", True, right=x != 60)
    rows = [
        ("Connector peak", "71.4", "35.2", "-36.2"),
        ("Adjacent cell", "33.3", "32.1", "-1.2"),
        ("Ambient air", "29.8", "29.4", "-0.4"),
    ]
    for i, (name, first, last, delta) in enumerate(rows):
        y = 497 + i * 36
        text(60, y, name, 11, INK, i == 0)
        for x, value in ((372, first), (472, last), (552, delta)):
            color = (HOT if x == 372 else TEAL) if i == 0 else MUTED
            text(x, y, value + " °C", 11, color, i == 0, right=True)
        line(48, y + 13, 564, y + 13)
    note(
        "Image review",
        "Use the follow-up scan in slot B. Keep the intake scan in slots A and C.",
        "View service record  >",
        "service",
    )
    pdf.showPage()

    frame(
        2,
        "service",
        "Service record",
        "Work order 2917    /    Follow-up visit    /    14 May 2026",
    )
    photo(2, "Archive copy", "12 May 2026     /     Retain this reference")
    text(316, 182, "Connector peak", 13, INK, True)
    rect(316, 204, 248, 155, "#f1f5f7")
    text(331, 226, "TEMPERATURE  /  °C", 8, MUTED, True)
    for y, label, value, color in ((254, "Intake", 71.4, HOT), (313, "Follow-up", 35.2, TEAL)):
        text(331, y, label, 10, INK, True)
        text(549, y, f"{value:.1f}", 11, color, True, right=True)
        rect(331, y + 10, 218, 12, "#dce6ea")
        rect(331, y + 10, 218 * value / 80, 12, color)
    text(316, 379, "Comparison at the same measurement point", 9, MUTED)
    text(48, 429, "Visit log", 17, INK, True)
    for i, (stamp, heading, detail) in enumerate(
        (
            (
                "08:15",
                "Arrival",
                "The team located module C4 and matched its serial number to the work order.",
            ),
            (
                "09:40",
                "Service",
                "The field team recorded a connector replacement on the west array.",
            ),
            ("10:25", "Follow-up", "A second scan recorded a peak of 35.2 °C at the marked point."),
        )
    ):
        y = 459 + 49 * i
        text(48, y, stamp, 10, TEAL, True)
        text(110, y, heading, 11, INK, True)
        text(110, y + 17, detail, 10, MUTED)
        line(48, y + 28, 564, y + 28)
    note(
        "Archive policy",
        "The original intake image identifies the inspection point for subsequent visits.",
        "<  Back to inspection",
        "survey",
    )
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def generate(folder):
    """Create missing sample files without overwriting an owner's edits."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / "Thermal inspection.pdf"
    replacement = folder / "After service.png"
    for path, content in ((source, report()), (replacement, scan(True))):
        if path.exists() and path.stat().st_size == len(content) and path.read_bytes() == content:
            continue
        with path.open("xb") as output:
            output.write(content)
    return source, replacement


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?", default=Path("build/examples"))
    for path in generate(parser.parse_args().folder):
        print(path.resolve())
