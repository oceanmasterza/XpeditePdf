"""Synthetic Harbour Works equipment loan. Two pages, seven fields, eight controls."""

from io import BytesIO

from reportlab.lib.colors import HexColor
from reportlab.pdfgen.canvas import Canvas


def sheet(*, flat=False, case=True, plate=False, returned=False):
    """The flat variant names a fixed desk instead of offering a radio group."""
    data = BytesIO()
    canvas = Canvas(data, pagesize=(540, 530), invariant=True)
    canvas.setTitle("Equipment loan")
    canvas.setAuthor("Harbour Works · Synthetic example")
    ink, teal, clay, pale = map(HexColor, ("#123447", "#08615C", "#B74222", "#E8F2EF"))
    style = dict(fillColor=pale, borderColor=teal, textColor=ink, borderWidth=1)
    form = canvas.acroForm

    def text(x, y, label, size=12, *, bold=False, color=ink):
        canvas.setFillColor(color)
        canvas.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        canvas.drawString(x, y, label)

    def header(number, title, subtitle):
        canvas.setFillColor(teal)
        canvas.rect(34, 486, 14, 14, stroke=0, fill=1)
        canvas.setFillColor(clay)
        canvas.rect(50, 486, 5, 14, stroke=0, fill=1)
        text(66, 489, "HARBOUR WORKS     /     EQUIPMENT DESK", 9, bold=True, color=teal)
        text(452, 489, f"0{number}    /    02", 10, bold=True)
        canvas.setStrokeColor(teal)
        canvas.line(34, 470, 506, 470)
        text(34, 418, title, 28, bold=True)
        text(34, 394, subtitle, color=teal)
        canvas.line(34, 54, 506, 54)
        text(34, 31, "DEMONSTRATION FORM     /     SYNTHETIC RECORD", 9, bold=True, color=teal)
        text(424, 31, "HW   /   EQ-07", 10, bold=True)

    def label(x, y, value):
        text(x, y, value, 10, bold=True, color=clay)

    def check(y, title, name, checked):
        form.checkbox(
            x=34, y=y, size=18, name=name, tooltip=title, checked=checked, fieldFlags="", **style
        )
        text(64, y + 5, title)

    header(1, "Equipment loan", "North basin     /     Issue desk     /     Field equipment")
    label(34, 345, "01     BORROWER")
    label(342, 345, "02     RECORD NUMBER")
    form.textfield(
        x=34,
        y=295,
        width=286,
        height=34,
        fontSize=14,
        maxlen=28,
        name="borrower",
        tooltip="Borrower name",
        fieldFlags="required",
        value="Sam Rivera",
        **style,
    )
    form.textfield(
        x=342,
        y=295,
        width=164,
        height=34,
        fontSize=14,
        maxlen=14,
        name="record",
        tooltip="Record number",
        fieldFlags="readOnly",
        value="HW-0018",
        **style,
    )
    label(34, 250, "03     EQUIPMENT")
    form.choice(
        x=34,
        y=200,
        width=472,
        height=34,
        fontSize=14,
        name="equipment",
        tooltip="Equipment type",
        options=["Survey tripod", "Range pole", "Field case"],
        value="Survey tripod",
        **style,
    )
    label(34, 154, "04     PACKING LIST")
    check(113, "Carry case included", "case_included", case)
    check(82, "Spare base plate included", "plate_included", plate)
    canvas.showPage()

    header(
        2, "Return details", "North basin     /     Record HW-0018     /     Equipment on page 1"
    )
    label(34, 345, "05     RETURN DESK")
    if flat:
        text(34, 302, "West landing")
    else:
        for x, location in ((34, "West landing"), (260, "Main workshop")):
            form.radio(
                x=x,
                y=297,
                size=18,
                name="desk",
                value=location,
                tooltip="Return desk",
                selected=x == 34,
                **style,
            )
            text(x + 30, 302, location)
    label(34, 241, "06     HANDOVER")
    check(195, "Equipment returned to stores", "returned", returned)
    canvas.setFillColor(pale)
    canvas.rect(34, 85, 472, 67, stroke=0, fill=1)
    text(50, 126, "Keep both pages together", 13, bold=True, color=teal)
    text(50, 103, "Use the record number to match the return with the original loan.", 11)
    canvas.showPage()
    canvas.save()
    return data.getvalue()
