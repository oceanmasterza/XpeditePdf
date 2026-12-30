"""Paired, warm single-page render and composition probes. No display or printer."""

import argparse
import gc
import json
import platform
import tempfile
from contextlib import closing
from math import ceil
from pathlib import Path
from statistics import median
from time import perf_counter_ns

import pymupdf as pdf
from PySide6 import __version__ as qt_version
from PySide6.QtGui import QImage, QPainter

from apps.night import recolour
from core.engine import Session


def specimen(target):
    """Black text, a coloured italic label, mixed graphics and a long text page."""
    with pdf.open() as doc:
        page = doc.new_page(width=612, height=792)
        page.insert_text((48, 62), "Field report", fontsize=24)
        page.insert_text((54, 92), "Station j4", fontsize=18, fontname="tibi", color=(0.8, 0, 0))
        texture = pdf.Pixmap(
            pdf.csRGB,
            512,
            256,
            bytes(c for y in range(256) for x in range(512) for c in (x // 2, y, 255 - x // 2)),
            False,
        )
        page.insert_image((50, 115, 562, 371), pixmap=texture)
        page.draw_rect((50, 384, 562, 388), width=0, fill=(0.03, 0.48, 0.44))
        for i in range(16):
            page.insert_text(
                (50, 420 + i * 20),
                f"Inspection {i + 1}   Coastal conditions and access to the lower landing",
            )
        page = doc.new_page(width=612, height=792)
        for i in range(84):
            page.insert_text(
                (24, 28 + i * 9),
                f"{i + 1:02}  " + "Inspect the upper landing, railings and deck. " * 3,
                fontsize=7,
            )
        doc.save(target)


def sample(doc, index, night, buffer):
    start = perf_counter_ns()
    data, raw = doc.render(index, 4 / 3, preview=True, night=night)
    raster = perf_counter_ns()
    image = QImage(
        raw, data["width"], data["height"], data["width"] * 3, QImage.Format.Format_RGB888
    )
    data["image"] = image
    paint = perf_counter_ns()
    with QPainter(buffer) as p:
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(buffer.rect(), image)
        if data.get("night_regions") is not None:
            recolour(p, buffer.rect(), buffer.size(), data)
    end = perf_counter_ns()
    return (raster - start) / 1e6, (end - paint) / 1e6, data, raw


def describe(values):
    return dict(
        median_ms=round(median(values), 3),
        p95_ms=round(sorted(values)[ceil(0.95 * len(values)) - 1], 3),
    )


def compare(doc, index, n):
    output = QImage(816, 1056, QImage.Format.Format_RGB32)
    timings = {False: ([], []), True: ([], [])}
    repeated = []
    gc.collect()
    for i in range(n + 2):
        previous = None
        # First use at this zoom without a warmed region cache. Retain
        # ordinary font and image caches for both sides of each pair.
        doc._regions = None
        for night in (True, False) if i % 2 else (False, True):
            engine, draw, data, pixels = sample(doc, index, night, output)
            if previous is not None and previous != (pixels, data["words"]):
                raise RuntimeError("The option changed a page buffer or its word positions.")
            previous = (pixels, data["words"])
            if night:
                regions = data["night_regions"]
                if regions is None or output.pixelColor(2, 2).getRgb()[:3] != (22, 28, 34):
                    raise RuntimeError("The test page did not use night colours.")
            elif output.pixelColor(2, 2).getRgb()[:3] != (255, 255, 255):
                raise RuntimeError("The original paper colour changed.")
            if i >= 2:
                timings[night][0].append(engine)
                timings[night][1].append(draw)
        again, _, check, raw = sample(doc, index, True, output)
        if check["night_regions"] != regions or previous != (raw, check["words"]):
            raise RuntimeError("A cached reading mask changed.")
        if i >= 2:
            repeated.append(again)
    return dict(
        words=len(data["words"]),
        protected=len(regions),
        repeat_night_worker=describe(repeated),
        original=dict(worker=describe(timings[False][0]), paint=describe(timings[False][1])),
        night=dict(worker=describe(timings[True][0]), paint=describe(timings[True][1])),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=25)
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("Choose a positive sample count.")
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "reading.pdf"
        specimen(path)
        with closing(Session(path)) as doc:
            report = dict(
                python=platform.python_version(),
                pymupdf=pdf.VersionBind,
                qt=qt_version,
                samples=args.samples,
                size=[816, 1056],
                mixed=compare(doc, 0, args.samples),
                dense=compare(doc, 1, args.samples),
            )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
