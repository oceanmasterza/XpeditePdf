"""Measure pairing separately from image equality. Run python -m benchmarks.scan_pair_audit.

The source recipe identifies each sheet, even when distinct sheets share a blank
template. PDFium checks every raster at the comparison scale. No OCR or page
identity metadata is embedded. Only the ordinary comparison request is timed.
"""

import json
import os
from contextlib import closing
from dataclasses import dataclass
from functools import cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter_ns
from unittest.mock import patch

import pypdfium2 as pdfium
import reportlab
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from benchmarks.compare_documents import digests
from core.compare import scan
from core.engine import Session

SIZE = (1088, 1536)


@dataclass(frozen=True)
class Case:
    name: str
    disk: str
    working: str = "ABCDE"
    offset: tuple[int, int] = (0, 0)
    dust: bool = False
    tilt: bool = False
    edit: bool = False


# Lowercase sheets share one unsigned template. Uppercase sheets have different
# layouts. Numbered copies differ only in the printed work order number.
CASES = (
    Case("exact", "FABCDE"),
    Case("right_one", "FABCDE", offset=(1, 0)),
    Case("diagonal_two", "ABFCDE", offset=(-2, 2)),
    Case("dust", "AFBCDE", dust=True),
    Case("tilt", "FABCDE", tilt=True),
    Case("edited_reading", "ABFCDE", offset=(1, -1), dust=True, edit=True),
    Case("repeat", "AzxyDE", "AxyDE"),
    Case("repeat_offset", "AzxyDE", "AxyDE", offset=(2, 0)),
    Case("serial_only", "A312DE", "A12DE", offset=(0, 1), dust=True),
)


@cache
def _font(size, bold):
    path = Path(reportlab.__file__).parent / "fonts" / ("VeraBd.ttf" if bold else "Vera.ttf")
    return ImageFont.truetype(str(path), size)


def _form(key, edit):
    titles = {
        "A": "Dock access register",
        "B": "Equipment issue",
        "C": "North channel soundings",
        "D": "Gauge readings",
        "E": "Delivery manifest",
        "F": "Covering memorandum",
    }
    template = key not in titles
    sheet = Image.new("L", SIZE, 255)
    draw = ImageDraw.Draw(sheet)

    def text(x, y, value, size=22, bold=False):
        draw.text((x, y), value, fill=33, font=_font(size, bold))

    text(74, 72, "WEST QUAY    /    PORT SERVICES", 23, True)
    text(811, 72, "14 June 2026")
    draw.line((74, 119, 1014, 119), 40, 4)
    text(74, 159, titles.get(key, "Maintenance request"), 48, True)
    if template:
        text(74, 265, "Work order", 23, True)
        if key.isdigit():
            text(335, 265, f"Q-0174{key}")
        for i, label in enumerate(("Location", "Reported by", "Priority", "Description", "Parts")):
            y = 330 + i * 154
            text(74, y, label)
            draw.rectangle((330, y, 1014, y + 124), outline=68, width=2)
    elif key == "F":
        text(74, 306, "To the harbour superintendent", 28, True)
        for i, line in enumerate(
            (
                "The shift supervisor returned five field records from the west quay.",
                "Please attach the signed instrument log to the maintenance file.",
                "The survey team will return on Tuesday to check the tide staff.",
            )
        ):
            text(74, 397 + i * 46, line)
        text(74, 729, "Port operations office", 23, True)
    elif key == "C":
        text(74, 265, "Water depth along the marked channel (metres)")
        for i in range(9):
            y = 355 + 90 * i
            text(76, y - 14, str(12 - i))
            draw.line((134, y, 1014, y), 128, 2)
        depths = (10, 8, 7, 7.4, 6, 7, 9, 11, 9, 8, 6, 5)
        points = [(134 + i * 80, 355 + (12 - d) * 90) for i, d in enumerate(depths)]
        draw.line(points, 22, 6)
        for x, y in points:
            draw.ellipse((x - 8, y - 8, x + 8, y + 8), 22)
        text(134, 1130, "West buoy")
        text(880, 1130, "East buoy")
    else:
        headings, rows, stride, value = {
            "A": (("Gate", "Arrival", "Vehicle"), 11, 66, "Pier"),
            "B": (("Locker", "Asset code", "Issued"), 6, 129, "Cabinet"),
            "D": (("Station", "Level (mm)", "Trend"), 15, 49, "Gauge"),
            "E": (("Load", "Pallets", "Destination"), 8, 95, "Crate"),
        }[key]
        columns = (88, 396, 758)
        draw.rectangle((74, 268, 1014, 325), 218)
        for x, label in zip(columns, headings, strict=True):
            text(x, 281, label, 24, True)
        for i in range(rows):
            y = 335 + i * stride
            level = 178 if edit and i == 6 else 130 + 3 * i
            entries = {
                "A": (f"{8 + i // 2:02}:{30 * (i % 2):02}", f"QC {450 + i}"),
                "B": (f"WT-{527 + i}", f"Team {1 + i % 3}"),
                "D": (str(level), "Rising" if i < 8 else "Steady"),
                "E": (str(11 + i), f"North shed {1 + i % 4}"),
            }
            for x, label in zip(columns, (f"{value} {i + 1:02}", *entries[key]), strict=True):
                text(x, y, label)
            draw.line((74, y + stride - 10, 1014, y + stride - 10), 125, 2)
    text(74, 1280, "Checked by")
    draw.line((244, 1304, 665, 1304), 64, 2)
    draw.rectangle((780, 1281, 805, 1306), outline=55, width=2)
    text(818, 1280, "Filed")
    draw.line((74, 1410, 1014, 1410), 55, 2)
    text(74, 1430, "SYNTHETIC RECORD    /    WEST QUAY", 18)
    return sheet


def _scan(case, key, index, revised):
    sheet = _form(key, revised and case.edit and key == "D")
    rng = Random(1701 + 100 * revised + index)
    if revised and case.offset != (0, 0):
        moved = Image.new("L", SIZE, 255)
        moved.paste(sheet, case.offset)
        sheet.close()
        sheet = moved
    if case.tilt:
        angle = (1 if revised else -1) * rng.uniform(0.06, 0.16)
        tilted = sheet.rotate(angle, Image.Resampling.BILINEAR, fillcolor=255)
        sheet.close()
        sheet = tilted
    if case.dust:
        pen = ImageDraw.Draw(sheet)
        for _ in range(750):
            pen.point((rng.randrange(SIZE[0]), rng.randrange(SIZE[1])), rng.randrange(100, 220))
    return sheet


def specimen(path, case, revised):
    labels = case.disk if revised else case.working
    data = BytesIO()
    canvas = Canvas(data, pagesize=(544, 768), invariant=True)
    expected = []
    for index, key in enumerate(labels):
        with _scan(case, key, index, revised) as image:
            expected.append(sha256(image.tobytes()).digest())
            canvas.drawImage(ImageReader(image), 0, 0, 544, 768)
            canvas.showPage()
    canvas.save()
    with path.open("xb") as stream:
        stream.write(data.getvalue())
    # Ensure the fixture, including actual shifts, survived PDF encoding.
    with closing(pdfium.PdfDocument(path)) as doc:
        assert len(doc) == len(expected)
        for i, digest in enumerate(expected):
            with closing(doc[i]) as page, closing(page.render(scale=2, grayscale=True)) as bitmap:
                assert (bitmap.width, bitmap.height) == SIZE
                assert sha256(bitmap.buffer).digest() == digest
    return expected


def score(case, codes, left, right):
    truth = {(i, case.disk.index(key)) for i, key in enumerate(case.working)}
    proposed, equal = set(), set()
    i = j = 0
    for code in codes:
        assert code in "SDW=R"
        if code not in "SW":
            proposed.add((i, j))
            assert (left[i] == right[j]) == (code in "=R"), (case.name, i, j, code)
            if code in "=R":
                equal.add((i, j))
            if code == "=":
                assert (i, j) in truth, "Wrong identity hidden as an exact match"
                assert left.count(left[i]) == right.count(right[j]) == 1, "Repeated exact match"
        i += code != "S"
        j += code != "W"
    assert i == len(left) and j == len(right)
    return dict(
        case=case.name,
        codes=codes,
        shared=len(truth),
        correct=len(truth & proposed),
        missed=len(truth - proposed),
        wrong=len(proposed - truth),
        ambiguous_wrong=len(equal - truth),
        positional=sum(i == j for i, j in truth),
    )


DOUBLE_INSERT = Case("two repeated runs", "AzxyBvtuDE", "AxyBtuDE")


def audit(folder, case, *, second=None):
    paths = folder / "Working.pdf", folder / "Selected.pdf"
    left = specimen(paths[0], case, False)
    right = specimen(paths[1], case, True)
    hashes = digests(paths)
    with patch.dict(os.environ, LOCALAPPDATA=str(folder)), closing(Session(paths[0])) as doc:
        state = doc.state()
        cancel = Event()
        start = perf_counter_ns()
        result = scan(doc, cancel, None, revision=doc.revision, path=paths[1], align=True)
        ms = (perf_counter_ns() - start) / 1e6
        automatic = score(case, result["codes"], left, right)
        if case.working != "ABCDE":
            # Simulate a reviewer who knows the first repeated sheet's identity
            # from external records. Keep this out of automatic accuracy.
            pin = [1, case.disk.index(case.working[1])]
            reviewed = scan(
                doc,
                cancel,
                None,
                revision=doc.revision,
                path=paths[1],
                align=True,
                stamp=result["stamp"],
                pin=pin,
            )
            manual = score(case, reviewed["codes"], left, right)
            automatic["with_known_pair"] = {
                "working": pin[0] + 1,
                "disk": pin[1] + 1,
                "correct": manual["correct"],
                "codes": manual["codes"],
            }
            if second is not None:
                other = [second, case.disk.index(case.working[second])]
                reviewed = scan(
                    doc,
                    cancel,
                    None,
                    revision=doc.revision,
                    path=paths[1],
                    align=True,
                    stamp=result["stamp"],
                    pin=[pin, other],
                )
                manual = score(case, reviewed["codes"], left, right)
                automatic["with_both_pairs"] = {
                    "working": other[0] + 1,
                    "disk": other[1] + 1,
                    "correct": manual["correct"],
                    "codes": manual["codes"],
                }
        assert doc.state() == state and not doc.doc.is_dirty
    assert hashes == digests(paths) and not list(folder.rglob("*.dpapi"))
    return dict(automatic, scan_ms=ms)


def main():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled.")
    Path("build").mkdir(exist_ok=True)
    rows = []
    for case in CASES:
        with TemporaryDirectory(dir="build", prefix="pair-audit-") as root:
            rows.append(audit(Path(root).resolve(), case))
    keys = ("shared", "positional", "correct", "missed", "wrong", "ambiguous_wrong")
    total = {key: sum(row[key] for row in rows) for key in keys}
    with TemporaryDirectory(dir="build", prefix="pair-audit-") as root:
        repeated = audit(Path(root).resolve(), DOUBLE_INSERT, second=4)
    print(json.dumps(dict(size=SIZE, cases=rows, total=total, double_insert=repeated), indent=2))


if __name__ == "__main__":
    main()
