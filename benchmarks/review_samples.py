"""Fictional bridge field book, a revised issue and two 144 dpi tiled scans."""

from io import BytesIO
from pathlib import Path

import pymupdf as pdf
from PIL import Image
from reportlab.lib.colors import HexColor
from reportlab.pdfgen.canvas import Canvas

from tests.tile_samples import tiled

INK, TEAL, FADE, PAPER, LINE, RUST, GOLD = map(
    HexColor, ("#123743", "#116860", "#D8EAE3", "#FCFAF3", "#BBCFC7", "#A64028", "#F8AE4C")
)
REGULAR, BOLD, SERIF = "Helvetica", "Helvetica-Bold", "Times-Bold"
NOTES = (
    (0, 205, "Add the upstream view to the site record."),
    (2, 350, "Match the west marker to photograph 04."),
    (2, 138, "Check the east drainage outlet after the next rain."),
)


def _text(c, x, y, text, size=12, font=REGULAR, color=INK, *, right=False):
    c.setFillColor(color)
    c.setFont(font, size)
    (c.drawRightString if right else c.drawString)(x, y, text)


def _box(c, x, y, w, h, color):
    c.setFillColor(color)
    c.rect(x, y, w, h, stroke=0, fill=1)


def _line(c, a, b, color=LINE, width=1):
    c.setStrokeColor(color)
    c.setLineWidth(width)
    c.line(*a, *b)


def _poly(c, color, *points):
    path = c.beginPath()
    path.moveTo(*points[0])
    for point in points[1:]:
        path.lineTo(*point)
    path.close()
    c.setFillColor(color)
    c.drawPath(path, stroke=0, fill=1)


def _elevation(c, y):
    """Draw the 3 x 24 m truss and water as vector artwork."""
    c.saveState()
    c.translate(44, y)
    _box(c, 0, 0, 524, 204, FADE)
    c.setFillColor(GOLD)
    c.circle(418, 152, 32, fill=1, stroke=0)
    for x, h, w in ((54, 164, 58), (80, 171, 36), (119, 164, 20), (341, 156, 65), (367, 163, 22)):
        _box(c, x, h, w, 2, PAPER)
    _poly(
        c,
        HexColor("#A6CEC0"),
        (0, 151),
        (57, 126),
        (160, 148),
        (238, 111),
        (316, 144),
        (407, 104),
        (524, 146),
        (524, 50),
        (0, 50),
    )
    _poly(
        c,
        HexColor("#619889"),
        (0, 102),
        (62, 128),
        (192, 95),
        (246, 101),
        (339, 81),
        (459, 114),
        (524, 104),
        (524, 50),
        (0, 50),
    )
    for x, h in ((8, 76), (24, 56), (47, 44), (473, 48), (491, 64), (514, 78)):
        for v in (0, 12, 24):
            _poly(c, TEAL, (x - 8, 68 + v), (x, 68 + h / 2 + v), (x + 8, 68 + v))
    _box(c, 0, 0, 524, 58, HexColor("#87BDB6"))
    for i in range(25):
        x = 18 + i * 73 % 445
        _box(c, x, 5 + i * 17 % 47, 9 + i * 13 % 37, 1.2, FADE if i % 3 else TEAL)
    for x, w, h in ((398, 38, 48), (409, 27, 42), (400, 32, 30), (414, 11, 24)):
        _box(c, x, h, w, 2, GOLD)
    _poly(c, TEAL, (0, 82), (64, 82), (86, 46), (0, 28))
    _poly(c, TEAL, (524, 82), (460, 82), (438, 46), (524, 28))
    for x in (64, 196, 328, 460):
        _box(c, x - 6, 42, 12, 41, INK)
        _box(c, x - 12, 76, 24, 7, INK)
        _box(c, x - 15, 40, 37, 2, FADE)
    for start in (64, 196, 328):
        for x in range(start, start + 132, 22):
            _line(c, (x, 88), (x + 11, 119), INK, 2.5)
            _line(c, (x + 11, 119), (x + 22, 88), INK, 2.5)
        _box(c, start + 10, 117, 112, 4, INK)
    _box(c, 0, 82, 524, 7, INK)
    _box(c, 0, 89, 524, 2, GOLD)
    c.restoreState()


def _sheet(c, number, title, subtitle):
    _box(c, 0, 0, 612, 792, PAPER)
    for i in range(3):
        x = 44 + i * 11
        _line(c, (x, 748), (x + 5.5, 758), TEAL, 2)
        _line(c, (x + 5.5, 758), (x + 11, 748), TEAL, 2)
    _box(c, 43, 745, 35, 2, RUST)
    _text(c, 89, 747, "ALDER CREEK    /    FIELD RECORDS", 10, BOLD, TEAL)
    _text(c, 568, 747, f"AC-17     /     0{number}", 10, BOLD, TEAL, right=True)
    _line(c, (44, 729), (568, 729), TEAL)
    _text(c, 44, 668, title, 43, SERIF)
    _text(c, 45, 637, subtitle, 14, REGULAR, TEAL)
    _line(c, (44, 55), (568, 55))
    _text(c, 44, 33, "SYNTHETIC FIELD BOOK     /     MAY 2026", 9, BOLD, TEAL)
    _text(c, 568, 33, f"SHEET   0{number}   /   03", 9, BOLD, TEAL, right=True)


def _overview(c):
    _sheet(c, 1, "Alder Creek Bridge", "Spring walkover report    /    Mill Lane crossing")
    _elevation(c, 401)
    _text(c, 44, 381, "South elevation, looking upstream", 10, REGULAR, TEAL)
    _text(c, 568, 381, "WEST TO EAST", 9, BOLD, TEAL, right=True)
    for x, title, value in (
        (44, "OVERALL LENGTH", "72 m"),
        (222, "SPAN LAYOUT", "3 × 24 m"),
        (401, "WALKWAY WIDTH", "2.8 m"),
    ):
        _line(c, (x, 347), (x + 163, 347), RUST, 2)
        _text(c, x, 325, title, 10, BOLD, RUST)
        _text(c, x, 285, value, 30, SERIF)
    _line(c, (44, 264), (568, 264))
    _text(c, 44, 220, "What the team recorded", 23, SERIF)
    _text(c, 44, 191, "The crew walked from the orchard gate to the east bank on 5 May.")
    _text(c, 44, 171, "They logged the approach markers, deck joints and outlet below the path.")
    _text(c, 44, 132, "Sheet 02 lists the return visits. Sheet 03 locates the three open items.")
    _text(c, 44, 112, "Use the same camera positions on each visit to compare the photographs.")
    c.showPage()


def _schedule(c, revised):
    _sheet(c, 2, "Work schedule", "Return visits    /    May 2026")
    _box(c, 44, 566, 524, 39, INK)
    for x, label in ((56, "STATION"), (179, "TASK"), (373, "TEAM"), (482, "VISIT")):
        _text(c, x, 581, label, 10, BOLD, PAPER)
    visits = (
        ("West gate", "Record marker number", "Survey", "08 May"),
        ("Pier A", "Repeat the joint photo", "Field", "11 May"),
        ("Midspan", "Measure deck joints", "Survey", "19 May" if revised else "12 May"),
        ("Pier B", "Index the detail shots", "Records", "20 May"),
        ("East bank", "Photograph the outlet", "Field", "21 May"),
        ("Site office", "File the contact sheets", "Records", "22 May"),
    )
    for i, (site, task, crew, date) in enumerate(visits):
        y = 534 - i * 51
        if i % 2 == 0:
            _box(c, 44, y - 19, 524, 51, HexColor("#EBF2EC"))
        _text(c, 56, y, site, 12, BOLD)
        _text(c, 179, y, task)
        _text(c, 373, y, crew, 12, REGULAR, TEAL)
        _text(c, 482, y, date, 12, BOLD)
        _line(c, (44, y - 19), (568, y - 19))
    _text(c, 44, 211, "Filing the photographs", 23, SERIF)
    _text(c, 44, 183, "Use the station name, visit date and frame number in each filename.")
    _box(c, 44, 99, 524, 56, FADE)
    _box(c, 44, 99, 4, 56, TEAL)
    _text(c, 60, 124, "EXAMPLE", 10, BOLD, TEAL)
    _text(c, 149, 122, "AC-17_West-gate_2026-05-08_04.jpg", 14, "Courier-Bold")
    c.showPage()


def _actions(c):
    _sheet(c, 3, "Field actions", "Three open items    /    West gate to east bank")
    _box(c, 44, 448, 524, 157, FADE)
    _poly(c, HexColor("#94C7BF"), (135, 448), (192, 605), (477, 605), (420, 448))
    _box(c, 77, 510, 458, 32, INK)
    for x in range(85, 532, 14):
        _box(c, x, 514, 1, 24, LINE)
    for i, x in enumerate((96, 306, 516), 1):
        c.setFillColor(RUST)
        c.circle(x, 526, 16, stroke=0, fill=1)
        _text(c, x - 7, 522, f"0{i}", 12, BOLD, PAPER)
    _text(c, 61, 579, "PLAN VIEW", 9, BOLD, TEAL)
    _text(c, 61, 468, "WEST GATE", 9, BOLD)
    _text(c, 279, 468, "MIDSPAN", 9, BOLD)
    _text(c, 551, 468, "EAST BANK", 9, BOLD, INK, right=True)
    tasks = (
        ("West approach marker", "Confirm the stamped number on the post beside the orchard gate."),
        ("Centre deck joint", "Record the opening in millimetres at both edges of the walkway."),
        ("East outlet", "Take one close view of the grate and one wide view from the path."),
    )
    for i, (title, description) in enumerate(tasks):
        y = 370 - i * 106
        _line(c, (44, y + 33), (568, y + 33))
        _text(c, 44, y, f"0{i + 1}", 18, BOLD, RUST)
        _text(c, 100, y, title, 21, SERIF)
        _text(c, 100, y - 27, description)
    c.showPage()


def _cover(c):
    _box(c, 0, 0, 612, 792, INK)
    _text(c, 44, 742, "ALDER CREEK    /    FIELD RECORDS", 10, BOLD, FADE)
    _text(c, 568, 742, "AC-17", 10, BOLD, FADE, right=True)
    _line(c, (44, 724), (568, 724), TEAL)
    _text(c, 44, 645, "REVISED ISSUE     /     MAY 2026", 11, BOLD, GOLD)
    _text(c, 44, 573, "Alder Creek Bridge", 54, SERIF, PAPER)
    _text(c, 44, 534, "Spring walkover report", 22, REGULAR, FADE)
    _elevation(c, 261)
    _text(c, 44, 192, "CHANGE RECORD", 10, BOLD, GOLD)
    _text(c, 44, 157, "The survey team moved the midspan visit to 19 May.", 17, REGULAR, PAPER)
    _text(c, 44, 131, "The remaining visits are unchanged.", 17, REGULAR, PAPER)
    _line(c, (44, 55), (568, 55), TEAL)
    _text(c, 44, 33, "SYNTHETIC FIELD BOOK     /     THREE SHEETS", 9, BOLD, FADE)
    c.showPage()


def _book(path, revised):
    stream = BytesIO()
    c = Canvas(stream, pagesize=(612, 792), invariant=True)
    c.setTitle(path.stem)
    c.setAuthor("Synthetic field records")
    if revised:
        _cover(c)
    _overview(c)
    _schedule(c, revised)
    _actions(c)
    c.save()
    with pdf.open(stream=stream.getvalue(), filetype="pdf") as doc:
        for (index, y, comment), reviewer in zip(
            NOTES, ("Site team", "Office team", "Site team"), strict=True
        ):
            page = doc[index + int(revised)]
            note = page.add_text_annot((535, 792 - y - 9), comment)
            note.set_info(title=reviewer)
        with path.open("xb") as output:
            output.write(doc.tobytes(deflate=True, no_new_id=True))


def generate(folder):
    """Create three new samples. Comparing original to revision with alignment gives S=D=."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    before = folder / "Bridge notes.pdf"
    after = folder / "Bridge notes - revised.pdf"
    scans = folder / "Bridge scans.tif"
    _book(before, False)
    _book(after, True)
    with pdf.open(before) as doc:
        frames = []
        try:
            for index in (0, 1):
                pix = doc[index].get_pixmap(dpi=144, annots=False)
                frames.append(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
            data = tiled(frames, tile=(256, 256), codec="tiff_adobe_deflate", dpi=(144, 144))
        finally:
            for frame in frames:
                frame.close()
    with scans.open("xb") as output:
        output.write(data)
    return before, after, scans
