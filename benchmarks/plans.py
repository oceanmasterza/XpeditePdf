"""A generated multi-sheet drawing and render diagnostic with no user data.

Run python -m benchmarks.plans. The diagnostic compares fresh clipped renders
with one reusable MuPDF display list, including first and last tile checksums.
"""

from pathlib import Path


def fixture(path, pages=3, *, links=False):
    from reportlab.lib.colors import HexColor
    from reportlab.pdfgen.canvas import Canvas

    out = Canvas(str(path), pagesize=(2400, 1680), invariant=True, pageCompression=1)
    out.setTitle("Cedar Junction / Synthetic plan set")
    ink, green, gray, orange = "#193247", "#007567", "#748992", "#B44225"

    def label(x, y, text, size=10, color=ink, bold=False):
        out.setFillColor(HexColor(color))
        out.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        out.drawString(x, y, text)

    def stroke(color, weight):
        out.setLineWidth(weight)
        out.setStrokeColor(HexColor(color))

    for n in range(pages):
        title = ("Site layout", "Access routes", "Service corridors")[n % 3]
        out.bookmarkPage(f"sheet{n}")
        out.addOutlineEntry(f"A{n + 1:02d}   {title}", f"sheet{n}", level=0)
        stroke(ink, 1.5)
        out.rect(42, 42, 2316, 1596)
        label(72, 1567, "CEDAR JUNCTION", 31, bold=True)
        label(403, 1567, title, 31, green)
        if links and pages == 3:
            for sheet, name in enumerate(("Site layout", "Access routes", "Service corridors")):
                x = 920 + sheet * 305
                active = n == sheet
                label(x, 1570, f"A{sheet + 1:02d}   {name}", 21, ink if active else green, True)
                if not active:
                    width = out.stringWidth(f"A{sheet + 1:02d}   {name}", "Helvetica-Bold", 21)
                    stroke(green, 1.5)
                    out.line(x, 1563, x + width, 1563)
                    out.linkRect("", f"sheet{sheet}", (x, 1559, x + width, 1595), thickness=0)
            stroke(ink, 1.5)
        label(1980, 1576, "DRAWING INDEX   /   TEST ISSUE", 12, gray, True)
        label(2220, 1567, f"A{n + 1:02d}", 36, bold=True)
        out.line(42, 1530, 2358, 1530)
        out.line(42, 152, 2358, 152)
        for row in range(7):
            for col in range(10):
                tag = f"{chr(65 + row)}{col + 1:02d}"
                x, y = 98 + col * 223, 213 + row * 185
                stroke(gray, 0.35)
                out.rect(x - 10, y - 9, 211, 160)
                out.rect(x, y, 191, 141)
                stroke(ink, 1.2)
                out.rect(x + 12, y + 26, 167, 93)
                for item in range(5):
                    left = x + 12 + item * 33.4
                    stroke(ink, 0.55)
                    out.line(left, y + 26, left, y + 119)
                    out.line(left, y + 60, left + 33.4, y + 60)
                    out.line(left, y + 85, left + 33.4, y + 85)
                    out.arc(left + 2, y + 63, left + 18, y + 79, 0, 90)
                    out.line(left + 10, y + 71, left + 18, y + 71)
                    label(left + 3, y + 98, f"{tag}-{item + 1}", 4, ink)
                    stroke(gray, 0.21)
                    for line in range(9):
                        out.line(left + 4 + line * 2.7, y + 30, left + 7 + line * 2.7, y + 53)
                stroke(green, 1.1)
                out.setDash(3, 2)
                out.line(x - 9, y + 16, x + 201, y + 16)
                out.setDash()
                for dot in range(10):
                    stroke(green, 0.55)
                    out.circle(x + 5 + dot * 20, y + 7, 3)
                label(x + 12, y + 126, f"BLOCK {tag}", 9, ink, True)
                label(x + 96, y + 126, f"CJ-{n + 1:02d}-{tag}", 8, orange, True)
                label(x + 143, y + 126, "REV 02", 6, gray)
        label(
            72,
            87,
            "SCHEMATIC     /     SYNTHETIC PLAN FOR VIEWER TESTS     /     DO NOT BUILD",
            14,
            ink,
            True,
        )
        label(1920, 87, "C-17     WEST DISTRICT", 13, gray)
        label(2220, 87, f"0{n + 1}   /   {pages:02d}", 14, green, True)
        out.showPage()
    out.save()
    return path


def main():
    import hashlib
    from contextlib import closing
    from math import ceil
    from statistics import median
    from tempfile import mkdtemp
    from time import perf_counter

    import pymupdf as pdf

    from core.engine import Session

    root = Path("build/plans")
    root.mkdir(exist_ok=True, parents=True)
    folder = Path(mkdtemp(dir=root, prefix="run-"))
    path = fixture(folder / "Cedar Junction.pdf")
    print(path, path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest())
    with closing(Session(path)) as session:
        page = session.doc[0]
        zoom = 6
        clips = [(768 * (i * 7 % 18), 768 * (i * 5 % 12)) for i in range(40)]
        for mode in ("fresh", "reused"):
            times = []
            expected = hashlib.sha256()
            begin = perf_counter()
            display = page.get_displaylist() if mode == "reused" else None
            init = 1000 * (perf_counter() - begin)
            for x, y in clips:
                start = perf_counter()
                picture = (display or page).get_pixmap(
                    matrix=pdf.Matrix(zoom, zoom),
                    clip=pdf.Rect(
                        (x - 2) / zoom, (y - 2) / zoom, (x + 770) / zoom, (y + 770) / zoom
                    ),
                    alpha=False,
                )
                times.append(1000 * (perf_counter() - start))
                expected.update(picture.samples_mv)
                del picture
            print(
                mode,
                "init, median, p95 ms",
                round(init, 3),
                round(median(times), 3),
                round(sorted(times)[ceil(0.95 * len(times)) - 1], 3),
                expected.hexdigest(),
            )
            if mode == "fresh":
                reference = expected.digest()
            else:
                assert expected.digest() == reference
            del display


if __name__ == "__main__":
    main()
