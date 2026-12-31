"""A synthetic field note with an editable block beside a tidal sketch."""

from io import BytesIO

from reportlab.lib.colors import HexColor
from reportlab.pdfgen.canvas import Canvas

ORIGINAL = ("Check the pier.", "Record the tide levels.", "File it.")
REVISED = ("Inspect the west pier", "before next high tide,", "then log all readings.")


def sheet(*, revised=False, centered=False, leading=24, lines=None):
    data = BytesIO()
    canvas = Canvas(data, pagesize=(540, 386), invariant=True)
    canvas.setTitle("Pier inspection")
    canvas.setAuthor("Synthetic test fixture")
    ink, teal, clay, pale = "#123447", "#08615C", "#B74222", "#E8F2EF"

    def text(x, y, label, face, size, color=ink):
        canvas.setFillColor(HexColor(color))
        canvas.setFont(face, size)
        canvas.drawString(x, y, label)

    def rect(x, y, w, h, fill):
        canvas.setFillColor(HexColor(fill))
        canvas.rect(x, y, w, h, stroke=0, fill=1)

    rect(32, 347, 14, 14, teal)
    rect(48, 347, 5, 14, clay)
    text(64, 350, "HARBOUR WORKS     /     FIELD NOTES", "Helvetica-Bold", 9, teal)
    text(450, 350, "NW   /   08", "Courier-Bold", 10)
    rect(32, 332, 476, 1, teal)
    text(32, 285, "Pier inspection", "Helvetica-Bold", 30)
    text(32, 260, "North basin    /    West landing    /    Tide station 4", "Helvetica", 12, teal)
    text(32, 214, "01     INSTRUCTIONS", "Helvetica-Bold", 10, clay)
    width = max(canvas.stringWidth(line, "Helvetica", 14) for line in ORIGINAL)
    for index, line in enumerate(lines or (REVISED if revised else ORIGINAL)):
        inset = (width - canvas.stringWidth(line, "Helvetica", 14)) / 2 if centered else 0
        text(32 + inset, 184 - index * leading, line, "Helvetica", 14)
    # The graphic intentionally has no words at the height of the paragraph.
    rect(265, 110, 243, 120, pale)
    rect(284, 173, 189, 10, ink)
    for x in (295, 350, 406, 461):
        rect(x, 131, 6, 70, ink)
    rect(295, 198, 172, 3, ink)
    for y in (127, 140, 153):
        for x in range(278, 475, 32):
            canvas.setStrokeColor(HexColor(teal))
            canvas.setLineWidth(1.5)
            canvas.bezier(x, y, x + 12, y + 11, x + 20, y - 11, x + 32, y)
    rect(483, 133, 4, 68, clay)
    for y in range(139, 202, 10):
        rect(478, y, 5, 2, clay)
    rect(32, 80, 476, 1, teal)
    text(32, 55, "KEEP WITH THE SHIFT RECORD", "Helvetica-Bold", 9, teal)
    text(32, 33, "Synthetic example for paragraph editing.", "Helvetica", 10)
    text(465, 33, "1 / 1", "Courier", 11)
    canvas.showPage()
    canvas.save()
    return data.getvalue()
