"""Two linked test sheets and independently generated expected edited copies."""

from io import BytesIO

from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from benchmarks.placements import HEIGHT, SLOTS, WIDTH, scan

TITLES = ("Service review", "Reference sheet")


def replacement():
    """Use a distinct resolution with the same aspect ratio as the source."""
    with Image.open(BytesIO(scan(True))) as picture:
        data = BytesIO()
        picture.resize((248, 155), Image.Resampling.LANCZOS).save(data, format="PNG")
        return data.getvalue()


def reference(edited=False, replaced=False):
    """Generate original or intended appearance without the production PDF engine."""
    raw = BytesIO()
    doc = Canvas(raw, pagesize=(WIDTH, HEIGHT), invariant=True)
    doc.setTitle("Field services | TH-042")
    doc.setAuthor("Synthetic verification")
    baseline = ImageReader(BytesIO(scan(False)))
    followup = ImageReader(BytesIO(replacement()))
    for i, title in enumerate(TITLES):
        doc.bookmarkPage(str(i))
        doc.addOutlineEntry(title, str(i))
        doc.setFillColorRGB(0.08, 0.19, 0.28)
        doc.rect(0, 716, WIDTH, 76, fill=1, stroke=0)
        doc.setFillColorRGB(1, 1, 1)
        doc.setFont("Helvetica-Bold", 17)
        doc.drawString(48, 745, title)
        doc.setFont("Helvetica", 11)
        doc.drawRightString(564, 745, f"TH-042  /  {i + 1:02}")
        change = edited and i == 0
        doc.setFillColorRGB(0, 0.375, 0.375)
        name = doc.beginText(48, 666)
        name.setFont("Times-BoldItalic", 25)
        name.setCharSpace(0.5 if change else 0)
        name.textOut("August" if change else "October")
        name.setCharSpace(0)
        doc.drawText(name)
        doc.setFillColorRGB(0.08, 0.19, 0.28)
        doc.setFont("Helvetica", 13)
        doc.drawString(48, 633, "October archive retained for comparison.")
        for j, (number, x, y, right, bottom) in enumerate(SLOTS):
            if number != i:
                continue
            doc.setFont("Helvetica-Bold", 10)
            doc.drawString(x, HEIGHT - y + 11, ("SERVICE", "INTAKE", "ARCHIVE")[j])
            image = followup if j == 0 and replaced else baseline
            doc.drawImage(image, x, HEIGHT - bottom, right - x, bottom - y)
        doc.setFont("Helvetica", 12)
        doc.drawString(48, 385, "Reviewed by field team 03. Keep the intake and archive unchanged.")
        doc.setFillColorRGB(0, 0.375, 0.375)
        doc.drawString(48, 341, TITLES[1 - i])
        doc.linkRect("", str(1 - i), (48, 337, 194, 356), thickness=0)
        doc.showPage()
    doc.save()
    return raw.getvalue()
