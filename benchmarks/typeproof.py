"""Generate the Riverwalk project brief and its independent typesetting reference."""

import argparse
from io import BytesIO
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.pdfgen.canvas import Canvas

INK, TEAL, SLATE = "#163144", "#006060", "#455f69"
MIST, RULE, CORAL = "#e7f2ee", "#c9dcd7", "#b3482b"
MONTH, REVISION = "October", "August"


def proof(month=MONTH):
    """Typeset the entire brief from source. Only the opening-month field varies."""
    payload = BytesIO()
    pdf = Canvas(payload, pagesize=(612, 792), invariant=True, pageCompression=1)
    pdf.setTitle("Riverwalk renewal | Project brief")
    pdf.setAuthor("Estuary Design Office")
    pdf.setSubject("Illustrative public realm proposal")
    width, height = 612, 792

    def text(x, y, value, face="Helvetica", size=11, color=INK, right=False):
        pdf.setFont(face, size)
        if color == TEAL:
            pdf.setFillColorRGB(0, 0.375, 0.375)
        else:
            pdf.setFillColor(HexColor(color))
        writer = pdf.drawRightString if right else pdf.drawString
        writer(x, height - y, value)

    def rect(x, y, w, h, color):
        pdf.setFillColor(HexColor(color))
        pdf.rect(x, height - y - h, w, h, fill=1, stroke=0)

    def line(x, y, x1, y1, color=RULE, weight=1):
        pdf.setStrokeColor(HexColor(color))
        pdf.setLineWidth(weight)
        pdf.line(x, height - y, x1, height - y1)

    def circle(x, y, radius, color):
        pdf.setFillColor(HexColor(color))
        pdf.circle(x, height - y, radius, stroke=0, fill=1)

    def frame(title, folio):
        pdf.bookmarkPage(str(folio))
        pdf.addOutlineEntry(title, str(folio))
        for i in range(3):
            y = height - 33 - 5 * i
            pdf.setStrokeColor(HexColor(TEAL))
            pdf.setLineWidth(2)
            pdf.bezier(48, y, 57, y + 8, 66, y - 8, 75, y)
        text(86, 42, "ESTUARY   /   DESIGN OFFICE", "Helvetica-Bold", 10, TEAL)
        text(width - 48, 42, "RW-26   /   BRIEF  04", "Courier-Bold", 10, SLATE, True)
        line(48, 62, width - 48, 62)
        text(47, 109, title, "Times-Bold", 36)
        line(48, height - 65, width - 48, height - 65)
        text(width - 48, height - 40, f"0{folio}    /    02", "Courier", 10, SLATE, True)

    def map_panel():
        # Clip the site diagram to its frame. The map contains no raster assets.
        pdf.saveState()
        clip = pdf.beginPath()
        clip.rect(48, height - 367, 516, 207)
        pdf.clipPath(clip, stroke=0)
        rect(48, 160, 516, 207, "#e1ecde")
        for x in (55, 154, 253, 352, 451, 550):
            for y in (150, 235, 320):
                rect(x, y, 84, 73, "#f3f1df")
                rect(x + 9, y + 8, 40, 35, "#e6dfc9")
                rect(x + 54, y + 8, 21, 55, "#e6dfc9")
        for x in range(62, 570, 32):
            for y in (181, 210, 335):
                circle(x, y + (x % 11), 6, "#a8cca5")
                circle(x + 3, y + (x % 11) - 2, 3, "#75a888")
        for stroke, weight, offset in (
            ("#adcfbd", 102, 0),
            ("#6db6c4", 72, 0),
            ("#9dd4d7", 1, -14),
            ("#9dd4d7", 1, 13),
            ("#ffffff", 9, 42),
            (CORAL, 4, 42),
        ):
            pdf.setStrokeColor(HexColor(stroke))
            pdf.setLineWidth(weight)
            pdf.bezier(
                18,
                height - 287 + offset,
                230,
                height - 128 + offset,
                354,
                height - 400 + offset,
                599,
                height - 241 + offset,
            )
        for x, y in ((111, 199), (309, 226), (498, 244)):
            circle(x, y, 8, "#ffffff")
            circle(x, y, 5.5, CORAL)
        text(75, 185, "Market", "Helvetica-Bold", 10)
        text(275, 208, "Landing", "Helvetica-Bold", 10)
        text(464, 224, "Gardens", "Helvetica-Bold", 10)
        rect(214, 263, 66, 17, "#6db6c4")
        text(216, 277, "Bell River", "Times-Italic", 15, "#185769")
        rect(48, 332, 176, 35, INK)
        line(61, 349, 86, 349, "#ff997c", 3)
        text(96, 353, "Proposed walkway", "Helvetica-Bold", 10, "#ffffff")
        pdf.restoreState()

    frame("Riverwalk renewal", 1)
    text(
        49,
        133,
        "A continuous walking route between Market Square and the riverside gardens.",
        "Times-Roman",
        14,
        SLATE,
    )
    map_panel()
    text(48, 384, "FIG 01   /   WEST BANK", "Courier-Oblique", 9, SLATE)
    text(564, 384, "Concept drawing, indicative only", "Helvetica-Oblique", 9, SLATE, True)
    for x, label in ((48, "TARGET OPENING"), (285, "LENGTH"), (441, "NEW SEATS")):
        text(x, 423, label, "Helvetica-Bold", 9, SLATE)
    text(48, 456, month, "Times-BoldItalic", 25, TEAL)
    text(142, 456, "2026", "Times-BoldItalic", 25, TEAL)
    text(285, 456, "1.8 km", "Times-Bold", 25)
    text(441, 456, "24", "Times-Bold", 25)
    line(48, 479, 564, 479)
    text(48, 516, "Design priorities", "Times-Bold", 21)
    for i, (name, detail) in enumerate(
        (
            (
                "A quieter arrival",
                "Set the west entrance back from the busiest corner of Market Square.",
            ),
            (
                "A view of the water",
                "Open the planting around the landing to reveal the bend in the river.",
            ),
            (
                "Seasonal planting",
                "Return in October to record autumn colour and check the young trees.",
            ),
        )
    ):
        y = 547 + 49 * i
        text(48, y, f"0{i + 1}", "Courier-BoldOblique", 12, CORAL)
        text(83, y, name, "Helvetica-Bold", 12)
        text(83, y + 17, detail, "Helvetica", 11, SLATE)
    text(
        48,
        701,
        "Illustrative proposal prepared for the neighbourhood forum.",
        "Times-Italic",
        12,
        SLATE,
    )
    text(48, 752, "View delivery programme  >", "Helvetica-Bold", 10, TEAL)
    pdf.linkRect("", "2", (48, 35, 202, 53), relative=0, thickness=0)
    pdf.showPage()

    # The second sheet is physically rotated. Draw its schedule upright in the
    # displayed landscape space and keep the return link in default PDF space.
    width, height = 792, 612
    pdf.setPageSize((width, height))
    pdf.setPageRotation(90)
    pdf.translate(height, 0)
    pdf.rotate(90)
    frame("Delivery programme", 2)
    text(49, 133, "Riverwalk renewal    /    Work packages for 2026", "Times-Roman", 14, SLATE)
    rect(48, 162, 696, 36, INK)
    text(62, 185, "WORK PACKAGE", "Helvetica-Bold", 9, "#ffffff")
    for i, name in enumerate(("May", "June", "July", "August", "September", "October")):
        x = 240 + i * 84
        text(x + 10, 185, name, "Helvetica-Bold", 10, "#ffffff")
        line(x, 198, x, 413)
    for i, (name, start, length) in enumerate(
        (
            ("Site survey", 0, 1),
            ("Path widening", 0.5, 2.5),
            ("Seating and signs", 2, 1.5),
            ("Garden planting", 3.5, 2),
            ("Seasonal review", 5, 1),
        )
    ):
        y = 198 + i * 43
        text(62, y + 26, f"0{i + 1}", "Courier-Bold", 10, SLATE)
        text(89, y + 26, name, "Helvetica", 11)
        rect(246 + 84 * start, y + 15, length * 84 - 12, 14, TEAL if i < 3 else CORAL)
        line(48, y + 43, 744, y + 43)
    rect(48, 446, 696, 74, MIST)
    text(64, 472, "Community review", "Helvetica-BoldOblique", 13, TEAL)
    text(
        64,
        495,
        "The October walk will document planting and seating along the full route.",
        "Times-Roman",
        14,
    )
    text(48, 572, "<  Return to project brief", "Helvetica-Bold", 10, TEAL)
    pdf.linkRect("", "1", (559, 48, 578, 196), relative=0, thickness=0)
    pdf.showPage()
    pdf.save()
    return payload.getvalue()


def generate(folder):
    folder = Path(folder)
    folder.mkdir(exist_ok=True, parents=True)
    path = folder / "Riverwalk brief.pdf"
    data = proof()
    if path.exists() and path.stat().st_size == len(data) and path.read_bytes() == data:
        return path
    with path.open("xb") as output:
        output.write(data)
    return path


def measure(source, samples):
    """Time edits to a disposable copy of the known sample and verify outside the timer."""
    import hashlib
    import json
    import math
    import os
    import platform
    import tempfile
    from contextlib import closing
    from importlib.metadata import version
    from statistics import median
    from threading import Event
    from time import perf_counter_ns
    from unittest.mock import patch

    import pypdfium2 as pdfium
    from PIL import ImageChops
    from pypdf import PdfReader

    from core import engine

    def inspect(raw):
        reader = PdfReader(BytesIO(raw), strict=True)
        assert len(reader.pages) == 2
        with pdfium.PdfDocument(raw) as document:
            return [
                (
                    page.render(scale=2).to_pil().convert("RGB"),
                    page.get_textpage().get_text_range().split(),
                    reader.pages[i].extract_text().split(),
                )
                for i, page in enumerate(document)
            ]

    def stats(key):
        values = sorted(row[key] for row in trials[1:])
        return [round(x, 3) for x in (median(values), values[math.ceil(0.95 * samples) - 1])]

    def source_hashes():
        folder = Path(engine.__file__).parent
        return {
            item.name: hashlib.sha256(item.read_bytes()).hexdigest()
            for item in sorted(folder.glob("*.py"))
        }

    root = Path(__file__).resolve().parents[1] / "build/typeproof"
    root.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=root, prefix="proof-"))
    original = source.read_bytes()
    if original != proof():
        raise ValueError("Use the unmodified Riverwalk sample")
    local = generate(folder)
    reference = proof(REVISION)
    (folder / "expected.pdf").write_bytes(reference)
    expected = inspect(reference)
    trials = []
    hashes = source_hashes()
    with patch.dict(os.environ, LOCALAPPDATA=str(folder)):
        for i in range(samples + 1):
            out = folder / f"saved-{i}.pdf"
            with closing(engine.Session(local)) as session:
                data, _ = session.render(0, 4 / 3)
                first, _ = [word for word in data["words"] if word[4] == MONTH]
                cancel = Event()
                start = perf_counter_ns()
                session.edit(
                    "replace", 0, cancel, lambda *_: None, rects=[first[:4]], value=REVISION
                )
                edited = perf_counter_ns()
                state = session.save(out, cancel)
                end = perf_counter_ns()
                assert not state["dirty"] and "warning" not in state
            assert local.read_bytes() == original
            raw = out.read_bytes()
            pages = []
            for (a, left, words), (b, right, saved) in zip(expected, inspect(raw), strict=True):
                assert a.size == b.size
                diff = ImageChops.difference(a, b)
                box = diff.getbbox()
                bad = (
                    sum(px != (0, 0, 0) for px in diff.crop(box).get_flattened_data()) if box else 0
                )
                pages.append(
                    dict(box=box, pixels_wrong=bad, pdfium=left == right, pypdf=words == saved)
                )
            trials.append(
                dict(
                    edit_ms=(edited - start) / 1e6,
                    save_ms=(end - edited) / 1e6,
                    total_ms=(end - start) / 1e6,
                    pages=pages,
                    bytes=len(raw),
                )
            )
    if hashes != source_hashes():
        raise RuntimeError("Engine source changed during this run. Repeat the measurement.")
    summary = {
        "sha256": hashlib.sha256(original).hexdigest(),
        "samples": samples,
        "exact": sum(
            all(not p["pixels_wrong"] and p["pdfium"] and p["pypdf"] for p in trial["pages"])
            for trial in trials[1:]
        ),
        "median_p95": {key: stats(key) for key in ("edit_ms", "save_ms", "total_ms", "bytes")},
    }
    data = dict(
        summary=summary,
        platform=platform.platform(),
        python=platform.python_version(),
        packages={
            name: version(name) for name in ("pymupdf", "pypdf", "pypdfium2", "pillow", "reportlab")
        },
        engine_sha256=hashes,
        reference_sha256=hashlib.sha256(reference).hexdigest(),
        warmup=trials[0],
        trials=trials[1:],
    )
    report = folder / "report.json"
    report.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(report)
    print(json.dumps(summary, indent=2))
    return summary["exact"] == samples


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", nargs="?", type=Path, default=Path("build/examples"))
    parser.add_argument(
        "--samples", type=int, default=0, help="Also benchmark this many saved copies"
    )
    args = parser.parse_args()
    if not 0 <= args.samples <= 100:
        parser.error("Expected 0..100 samples")
    sample = generate(args.folder)
    print(sample.resolve())
    if args.samples and not measure(sample, args.samples):
        raise SystemExit("Output differs from the independent appearance or extraction reference")
