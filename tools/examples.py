"""Generate the owner's three-page smoke fixture with no customer data."""

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas


def bars(values, color):
    image = Image.new("RGB", (1400, 500), "#F2F6F7")
    page = ImageDraw.Draw(image)
    for i, n in enumerate(values):
        x = 85 + i * 185
        page.rounded_rectangle((x, 446 - n * 4, x + 120, 446), 8, fill=color)
    return image


def build(folder):
    folder.mkdir(exist_ok=True, parents=True)
    out = folder / "Library report.pdf"
    pdf = Canvas(str(out), pagesize=(612, 792), invariant=True)
    pdf.setTitle("Library report | Synthetic test document")
    ink = "#192F44"
    teal = "#08796F"

    def text(x, y, size, value, bold=False, color=ink):
        pdf.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        pdf.setFillColor(HexColor(color))
        pdf.drawString(x, y, value)

    def header(number, title):
        pdf.setFillColor(HexColor(teal))
        pdf.rect(54, 725, 18, 18, fill=1, stroke=0)
        text(82, 729, 11, "RIVER STREET     /     COMMUNITY LIBRARY", True, teal)
        text(520, 729, 11, f"0{number}   /   03", True, teal)
        text(54, 651, 34, title, True)
        pdf.setStrokeColor(HexColor("#CCD9DC"))
        pdf.line(54, 78, 558, 78)
        text(54, 52, 10, "Synthetic document for testing Reader and Editor", False, "#425A6D")

    header(1, "Weekly visitor report")
    text(54, 595, 18, "The library is open today.")
    text(54, 561, 14, "The reading room will remain open until six in the evening.")
    text(54, 535, 14, "All visitors can borrow books and use the study tables.")
    text(54, 462, 11, "VISITORS BY DAY", True, teal)
    pdf.drawImage(ImageReader(bars([55, 80, 62, 75, 68, 97, 88], teal)), 54, 260, 504, 180)
    for i, day in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")):
        text(96 + i * 66.6, 243, 10, day)
    text(54, 214, 13, "Saturday was the busiest day of the week.", True)
    text(54, 188, 12, "The team will open a second desk for the afternoon shift.")
    pdf.showPage()
    header(2, "A note for volunteers")
    text(54, 590, 15, "Please check the invoice number before you send the report.")
    text(54, 557, 15, "The final amount is 250 dollars.")
    text(54, 484, 15, "Please keep the reference code AZ-1203 with the receipt.")
    text(54, 451, 15, "The next delivery is scheduled for 14 July.")
    text(54, 346, 11, "SPANISH EDITION", True, teal)
    text(54, 304, 15, "La biblioteca está abierta hoy.")
    text(54, 271, 15, "El importe final es de 250 dólares.")
    pdf.showPage()

    # The third page contains a single raster. Never put hidden text in this source.
    scan = Image.new("RGB", (2040, 2640), "white")
    pen = ImageDraw.Draw(scan)
    for i, line in enumerate(
        (
            "River Street Library",
            "Invoice number 7821",
            "The final amount is 250 dollars",
            "Payment received in full",
        )
    ):
        font = ImageFont.truetype("arial.ttf", 82 if i == 0 else 64)
        pen.text((165, 250 + i * 220), line, font=font, fill=ink)
    buffer = BytesIO()
    scan.save(buffer, format="PNG")
    pdf.drawImage(ImageReader(buffer), 0, 0, 612, 792)
    pdf.showPage()
    pdf.save()
    bars([35, 55, 71, 61, 85, 97, 68], "#3559B8").save(folder / "Replacement.png")
    return out


if __name__ == "__main__":
    print(build(Path("build/examples")))
