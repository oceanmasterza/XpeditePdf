"""Independent R14 references for a full-paper preview or a Qt PDF device.

Paper and left/top/right/bottom margins are in points after paper orientation.
Indices are zero-based and specify the expected physical output order. Nothing
in this module invokes a print service, starts a GUI or imports the app.
"""

from contextlib import closing
from pathlib import Path

import pymupdf as pdf
import pypdfium2 as pdfium
from PIL import Image, ImageChops, ImageStat

LETTER = (612, 792)
MARGINS = (36, 54, 72, 18)
# Visible unrotated width, height, rotation, then media outside the crop box.
PAGES = (
    (216, 312, 0, (0, 0, 0, 0)),
    (480, 288, 90, (36, 22, 14, 46)),
    (900, 540, 180, (0, 0, 0, 0)),
    (936, 612, 270, (21, 63, 53, 17)),
)
WHITE = (255, 255, 255)
RED, TEAL, BLUE, GOLD = (204, 25, 49), (4, 155, 114), (39, 82, 202), (246, 165, 25)
PRINT = pdf.PDF_ANNOT_IS_PRINT
# x fraction, flags, annotation RGB, expected printed RGB. All are at y=0.68.
NOTES = (
    (0.2, 0, RED, WHITE),
    (0.4, PRINT, TEAL, TEAL),
    (0.6, PRINT | pdf.PDF_ANNOT_IS_NO_VIEW, BLUE, BLUE),
    (0.8, PRINT | pdf.PDF_ANNOT_IS_HIDDEN, GOLD, WHITE),
)


def rgb(color):
    return tuple(c / 255 for c in color)


def make_source(path):
    """Create a disposable four-page PDF without replacing any existing file."""
    path = Path(path)
    with pdf.open() as doc:
        for index, (w, h, angle, (x, y, right, bottom)) in enumerate(PAGES):
            page = doc.new_page(width=x + w + right, height=y + h + bottom)

            def rect(left, top, right, bottom):
                return pdf.Rect(x + left * w, y + top * h, x + right * w, y + bottom * h)

            def block(box, ink):
                page.draw_rect(box, color=None, fill=rgb(ink))

            # Bright media bleed must disappear. The dark outer frame gives
            # the verifier a precise visible crop edge including on white paper.
            block(page.rect, (242, 21, 214))
            crop = rect(0, 0, 1, 1)
            block(crop, (19, 35, 68))
            block(rect(0.025, 0.025, 0.975, 0.975), WHITE)
            block(rect(0.07, 0.07, 0.40, 0.25), RED)
            block(rect(0.77, 0.09, 0.92, 0.43), TEAL)
            block(rect(0.58, 0.82, 0.93, 0.92), GOLD)
            badge = (RED, TEAL, BLUE, GOLD)[index]
            block(rect(0.09, 0.79, 0.32, 0.93), badge)
            page.insert_text(
                (x + 0.09 * w, y + 0.48 * h),
                f"R14  /  {index + 1}",
                fontsize=min(w, h) * 0.11,
                fontname="hebo",
            )
            for cx, flags, ink, _ in NOTES:
                note = page.add_rect_annot(rect(cx - 0.06, 0.62, cx + 0.06, 0.74))
                note.set_colors(stroke=rgb(ink), fill=rgb(ink))
                note.set_flags(flags)
                note.update()
            page.set_cropbox(crop)
            page.set_rotation(angle)
        raw = doc.tobytes(garbage=1, deflate=True)
    with path.open("xb") as stream:
        stream.write(raw)
    return path


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def expected_box(index, paper=LETTER, margins=MARGINS, mode="fit"):
    """Return the expected physical (left, top, right, bottom) in points."""
    require(mode in ("fit", "shrink"), "Expected fit or shrink")
    require(0 <= index < len(PAGES), "Invalid source page")
    left, top, right, bottom = margins
    pw, ph = paper
    aw, ah = pw - left - right, ph - top - bottom
    require(min(margins) >= 0 and min(aw, ah) > 0, "Empty printable area")
    w, h, rotation, _ = PAGES[index]
    if rotation % 180:
        w, h = h, w
    scale = min(aw / w, ah / h)
    if mode == "shrink":
        scale = min(scale, 1)
    x = left + (aw - w * scale) / 2
    y = top + (ah - h * scale) / 2
    return x, y, x + w * scale, y + h * scale


def render(page):
    with closing(page.render(scale=2, optimize_mode="print", draw_annots=True)) as bitmap:
        return bitmap.to_pil().convert("RGB")


def check_landmarks(image, index):
    """Check appearance and absence. A global similarity score can miss one note."""
    marks = [
        (0.23, 0.16, RED),
        (0.84, 0.23, TEAL),
        (0.75, 0.87, GOLD),
        (0.2, 0.86, (RED, TEAL, BLUE, GOLD)[index]),
        *((x, 0.68, expected) for x, _, _, expected in NOTES),
    ]
    for cx, cy, expected in marks:
        u, v = cx, cy
        for _ in range(PAGES[index][2] // 90):
            u, v = 1 - v, u
        got = image.getpixel((int(u * image.width), int(v * image.height)))
        require(
            max(abs(a - b) for a, b in zip(got, expected)) <= 24,
            f"Page {index + 1} at {cx},{cy} expected {expected}, got {got}",
        )


def verify_sheet(source, index, sheet, *, paper=LETTER, margins=MARGINS, mode="fit"):
    """Check one RGB PIL image or QImage including all the physical paper margins."""
    box = expected_box(index, paper, margins, mode)
    with pdfium.PdfDocument(source) as doc, closing(doc[index]) as page:
        require(len(doc) == len(PAGES), "Expected the four-page R14 source")
        reference = render(page)
    check_landmarks(reference, index)
    if not isinstance(sheet, Image.Image):
        sheet = Image.fromqimage(sheet)
    sheet = sheet.convert("RGB")
    sx, sy = sheet.width / paper[0], sheet.height / paper[1]
    require(abs(sx - sy) <= 2 / min(paper), "Wrong paper orientation or aspect")
    px = tuple(round(v * scale) for v, scale in zip(box, (sx, sy, sx, sy)))
    ink = sheet.convert("L").point(lambda value: 255 if value < 150 else 0).getbbox()
    require(ink, f"Blank output for page {index + 1}")
    error = max(abs(a - b) for a, b in zip(ink, px))
    require(error <= max(2, 1.5 * sx), f"Page {index + 1} expected frame {px}, got {ink}")
    actual = sheet.crop(px)
    check_landmarks(actual, index)
    # Compare the cropped print area alone so white paper cannot dilute errors.
    # Downsampling suppresses isolated antialiasing differences around type.
    size = tuple(max(1, round(n / 4)) for n in reference.size)
    diff = ImageChops.difference(reference.resize(size), actual.resize(size))
    mean = sum(ImageStat.Stat(diff).mean) / 3
    require(mean <= 5, f"Page {index + 1} mean RGB difference {mean:.2f}/255")
    return dict(index=index, expected_pt=box, measured_px=ink, edge_error_px=error, mean_rgb=mean)


def verify_output(source, output, indices=range(4), *, paper=LETTER, margins=MARGINS, mode="fit"):
    """Reopen an existing PDF print artifact independently and verify every sheet."""
    indices = tuple(indices)
    reports = []
    with pdfium.PdfDocument(output) as doc:
        require(indices and len(doc) == len(indices), "Unexpected sheet count")
        for i, index in enumerate(indices):
            with closing(doc[i]) as page:
                require(
                    max(abs(a - b) for a, b in zip(page.get_size(), paper)) <= 0.5,
                    f"Sheet {i + 1} has unexpected paper size {page.get_size()}",
                )
                reports.append(
                    verify_sheet(
                        source, index, render(page), paper=paper, margins=margins, mode=mode
                    )
                )
    return reports
