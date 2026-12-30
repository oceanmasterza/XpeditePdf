"""A synthetic two-grid port record for spreadsheet export and PDF inspection."""

from io import BytesIO

from reportlab.lib.colors import HexColor
from reportlab.pdfgen.canvas import Canvas

CREWS = [
    ["Crew", "Station", "Shift"],
    ["North", "West pier", "05:00"],
    ["South", "Dock 4", "06:30"],
]
DISPATCH = [
    ["Ticket", "Equipment", "Reference", "Quantity"],
    ["00123", "Survey tripod", "=1+2", "+037.00"],
    ["00901", "Range pole", "01/08/26", "14"],
    ["01210", "Café, west", "O'Neil & Sons", ""],
    ["01244", "Protective case", "@desk", "001"],
]


def sheet():
    """Keep title, deck, labels and footer outside both grids."""
    data = BytesIO()
    canvas = Canvas(data, pagesize=(540, 648), invariant=True)
    canvas.setTitle("Harbour ledger")
    canvas.setAuthor("Harbour Works · Synthetic example")
    ink, teal, accent, pale = map(HexColor, ("#15374B", "#07655D", "#B74524", "#E6F2EF"))

    def label(x, y, text, size=11, *, bold=False, color=ink):
        canvas.setFillColor(color)
        canvas.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        canvas.drawString(x, y, text)

    def grid(top, xs, rows):
        step = 31
        canvas.setFillColor(pale)
        canvas.rect(xs[0], top - step, xs[-1] - xs[0], step, stroke=0, fill=1)
        canvas.setStrokeColor(teal)
        canvas.setLineWidth(0.75)
        canvas.grid(xs, [top - step * i for i in range(len(rows) + 1)])
        for n, row in enumerate(rows):
            for x, value in zip(xs[:-1], row, strict=True):
                if value:
                    label(
                        x + 9, top - step * n - 19, value, bold=not n, color=teal if n == 0 else ink
                    )

    canvas.setFillColor(teal)
    canvas.rect(34, 600, 16, 16, stroke=0, fill=1)
    canvas.setFillColor(accent)
    canvas.rect(52, 600, 6, 16, stroke=0, fill=1)
    label(69, 604, "HARBOUR WORKS    /    FIELD SERVICES", 10, bold=True, color=teal)
    label(443, 604, "HW   /   08", 10, bold=True)
    label(34, 551, "Harbour ledger", 30, bold=True)
    label(
        34, 526, "North basin     /     Equipment dispatch     /     1 August 2026", 12, color=teal
    )
    label(34, 476, "01     MORNING CREWS", 10, bold=True, color=accent)
    grid(460, [34, 158, 353, 506], CREWS)
    label(34, 318, "02     DISPATCH LOG", 10, bold=True, color=accent)
    grid(302, [34, 118, 262, 401, 506], DISPATCH)
    label(34, 112, "Keep ticket numbers and references exactly as printed.", 12, bold=True)
    label(34, 91, "An empty quantity means the team has not confirmed that item.")
    canvas.setStrokeColor(teal)
    canvas.line(34, 56, 506, 56)
    label(34, 33, "DEMONSTRATION RECORD     /     SYNTHETIC DATA", 9, bold=True, color=teal)
    label(468, 33, "1   /   1", 9, bold=True)
    canvas.showPage()
    canvas.save()
    return data.getvalue()
