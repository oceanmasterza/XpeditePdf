"""Independent saved-output checks for packaged link and table edits."""

from pypdf import PdfReader

from tests.frozen_recovery import require
from tests.test_text_fidelity import pixels

MOVED = ("Inspect tide levels at", "the west pier then log", "all readings.")


PHRASE = ("Record pier positions", "Read pier and file", "the tide readings.")


def embedded_note(revised=False):
    from pathlib import Path

    import reportlab
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    from tests.test_reflow_reference import proof

    face = "LayoutVera"
    if face not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(
            TTFont(face, str(Path(reportlab.__file__).parent / "fonts/Vera.ttf"))
        )
    if revised:
        return proof(PHRASE, face=face, align="center", leading=27)
    return proof(face=face)


def embedded_bytes(reader):
    fonts = reader.pages[0]["/Resources"]["/Font"]
    (font,) = [
        ref.get_object() for ref in fonts.values() if ref.get_object()["/Subtype"] == "/TrueType"
    ]
    return font["/FontDescriptor"]["/FontFile2"].get_data()


def sheet(phase, edited=False):
    from tests.test_table_cells import ROWS, invoice

    if phase == "rowresize":
        from tests.test_table_row import styled_grid

        row = ["Pier\nEast" if edited else "", "North\nHarbour", "39.75" if edited else ""]
        return styled_grid(row, "center", first=True)

    rows = [row.copy() for row in ROWS]
    if phase == "rowlines":
        rows[0][0] = "Pier\nEast" if edited else "Pier\nWest"
    else:
        rows[0][2] = "39.75" if edited else ""
    return invoice(rows=rows)


def prepare(phase, source):
    if phase in ("linked", "wordlink", "phraselink"):
        import pymupdf as pdf

        from benchmarks.reflow import sheet as note

        with pdf.open(stream=embedded_note() if phase == "phraselink" else note()) as doc:
            for label in ("Appendix", "Tide station 4"):
                doc.new_page(width=540, height=386).insert_text((40, 80), label)
            rect = "104 155 127 176" if phase == "wordlink" else "25 115 240 205"
            if phase == "phraselink":
                rect = "101 172 157 187"
            ref = doc.get_new_xref()
            doc.update_object(
                ref,
                f"<</Type/Annot/Subtype/Link/Rect[{rect}]/Border[0 0 0]"
                f"/Dest[{doc[2].xref} 0 R /Fit]>>",
            )
            doc.xref_set_key(doc[0].xref, "Annots", f"[{ref} 0 R]")
            doc.save(source)
    elif phase == "tint":
        from tests.test_background import sample

        source.write_bytes(sample())
    elif phase == "showlayers":
        from tests.test_visibility import sample

        source.write_bytes(sample())
    elif phase == "artpaint":
        from tests.test_vector_paint import scene

        source.write_bytes(scene())
    elif phase == "imagepaint":
        from tests.test_image_paint import prepare as images

        images(source)
    elif phase == "retarget":
        from tests.test_page_links import LOCAL, guide

        guide(source, [LOCAL])
    else:
        source.write_bytes(sheet(phase))


def check(phase, source, output):
    if phase == "tint":
        from tests.test_background import check as check_background

        return check_background(output, (255, 246, 218))
    if phase == "showlayers":
        from tests.test_visibility import check as check_layers

        return check_layers(output)
    if phase == "artpaint":
        from tests.test_vector_paint import check as check_vector

        return check_vector(output, (0, 0, 128))
    if phase == "imagepaint":
        import pymupdf as pdf

        from tests.test_image_paint import verify

        reference = output.parent.parent / "expected.pdf"
        with pdf.open(source) as doc:
            page = doc[0]
            resources = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
            doc.xref_set_key(resources, "ExtGState", "<</Expected<</ca .43 /BM /Multiply>>>>")
            opening = page.get_contents()[1]
            doc.update_stream(opening, b"q /Expected gs\n")
            doc.save(reference)
        return verify(source, output, reference)
    reader = PdfReader(output, strict=True)
    if phase in ("retarget", "linked", "wordlink", "phraselink"):
        require(len(reader.pages) == 3, "Unexpected guide length")
        (link,) = reader.pages[0]["/Annots"]
        mark = link.get_object()
        require(
            mark["/Dest"][0] == reader.pages[2].indirect_reference
            and mark["/Dest"][1] == "/Fit"
            and "/A" not in mark,
            "Incorrect page destination",
        )
        expected = [25, 115, 240, 205] if phase == "linked" else [40, 20, 122, 56]
        if phase == "phraselink":
            # Centered last row starts 16.75146 pt inside the frame. The
            # original prefix "Record " measured 53.69629 pt in Vera.
            expected = [64.05518, 142, 120.05518, 157]
            require(
                all(abs(a - b) < 0.02 for a, b in zip(mark["/Rect"], expected, strict=True)),
                "Incorrect moved link rectangle",
            )
            font = embedded_bytes(PdfReader(source, strict=True))
            require(font and embedded_bytes(reader) == font, "Embedded font changed")
        elif phase == "wordlink":
            # Independent Helvetica advances from ReportLab. Centering moves
            # "tide" 17.507 pt left and up one original 24 pt baseline.
            expected = [86.493, 179, 109.493, 200]
            require(
                all(abs(a - b) < 0.001 for a, b in zip(mark["/Rect"], expected, strict=True)),
                "Incorrect moved link rectangle",
            )
        else:
            require(list(mark["/Rect"]) == expected, "Incorrect link rectangle")
        original = source.read_bytes()
        if phase in ("linked", "wordlink", "phraselink"):
            from io import BytesIO

            from benchmarks.reflow import sheet as note

            revised = (
                embedded_note(True)
                if phase == "phraselink"
                else note(
                    revised=True,
                    centered=True,
                    leading=27,
                    lines=MOVED if phase == "wordlink" else None,
                )
            )
            reference = PdfReader(BytesIO(revised), strict=True)
            require(
                reader.pages[0].extract_text().split() == reference.pages[0].extract_text().split(),
                "Incorrect rewrapped paragraph or reading order",
            )
        for i in range(3):
            target = (
                revised if phase in ("linked", "wordlink", "phraselink") and i == 0 else original
            )
            require(
                pixels(output.read_bytes(), i).tobytes() == pixels(target, i).tobytes(),
                "Page appearance changed",
            )
    else:
        from tests.test_table_row import compare

        require(len(reader.pages) == 1, "Unexpected table page count")
        compare(output, sheet(phase, True))
