"""Independent replacement checks using generated content and isolated recovery files."""

from contextlib import closing
from ctypes import c_double
from io import BytesIO
from pathlib import Path
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
import reportlab
from PIL import Image, ImageChops
from pypdf import PdfReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from core.engine import Session


def edit(session, kind, **opts):
    return session.edit(kind, 0, Event(), lambda *_: None, **opts)


def words(session):
    return session.render(0, 1)[0]["words"]


def replace(session, word, value="EDIT", **opts):
    return edit(session, "replace", rects=[word[:4]], value=value, **opts)


def pixels(path):
    with pdfium.PdfDocument(path) as doc:
        return [p.render(scale=2).to_pil().convert("RGB") for p in doc]


def compare(actual, expected):
    assert actual.size == expected.size
    assert ImageChops.difference(actual, expected).getbbox() is None


def unsafe(source, scenario):
    """Every case contains a token. The viewer can suppress unsafe selections."""
    with pdf.open() as doc:
        page = doc.new_page(width=500, height=240)
        if scenario in {"font", "ink"}:
            page.insert_text((40, 90), "TAR", fontsize=16)
            page.insert_text(
                (40 + pdf.get_text_length("TAR", fontsize=16), 90),
                "GET",
                fontsize=16,
                fontname="hebo" if scenario == "font" else "helv",
                color=(0, 0, 1) if scenario == "ink" else None,
            )
        else:
            page.insert_text(
                (40, 90),
                "TARGET",
                fontsize=16,
                render_mode=3 if scenario == "invisible" else 0,
                fill_opacity={"zero": 0, "faded": 0.35}.get(scenario, 1),
                color=(1, 1, 1) if scenario == "white" else None,
            )
        first = page.get_contents()[0]
        data = doc.xref_stream(first)
        if scenario == "crop":
            page.set_cropbox(pdf.Rect(0, 0, 80, 240))
        elif scenario == "crop-bottom":
            page.set_cropbox(pdf.Rect(0, 0, 500, 88))
        elif scenario == "actual-text":
            marked = b"/Span << /ActualText (TARGET) >> BDC\n" + data + b"\nEMC\n"
            doc.update_stream(first, marked)
        elif scenario == "clip-right":
            doc.update_stream(first, b"q 0 0 80 200 re W n\n" + data + b"\nQ\n")
        elif scenario == "clip-top":
            doc.update_stream(first, b"q 0 155 500 200 re W* n\n" + data + b"\nQ\n")
        elif scenario == "vector":
            page.draw_rect((40, 60, 65, 120), fill=(0, 0, 0.3), color=None)
        elif scenario == "stroke":
            page.draw_line((20, 85), (63, 85), width=20, color=(0, 0, 0.7))
        elif scenario == "annotation":
            cover = page.add_rect_annot((30, 65, 130, 112))
            cover.set_colors(fill=(0, 0, 1))
            cover.update()
        elif scenario == "raster":
            data = BytesIO()
            Image.new("RGB", (90, 40), "green").save(data, format="PNG")
            page.insert_image((30, 65, 130, 112), stream=data.getvalue(), keep_proportion=False)
        elif scenario == "blend":
            res = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
            doc.xref_set_key(res, "ExtGState", "<< /GS1 << /Type /ExtGState /BM /Screen >> >>")
            doc.update_stream(first, b"q /GS1 gs\n" + data + b"\nQ\n")
        elif scenario == "duplicate":
            page.insert_text((40, 90), "TARGET", fontsize=16)
        elif scenario == "shear":
            doc.update_stream(first, data.replace(b"1 0 0 1", b"1 0 .25 1"))
        elif scenario in {"tracking", "condensed"}:
            state = b"2 Tc" if scenario == "tracking" else b"75 Tz"
            doc.update_stream(first, data.replace(b"BT", b"BT " + state))
        elif scenario == "differences":
            # Keep /helv live after removing the target. A global extraction
            # check sees EDIT elsewhere even when this position becomes QDIT.
            page.insert_text((40, 160), "KEPT", fontsize=16)
            page.insert_text((40, 200), "EDIT", fontname="cour", fontsize=16)
            doc.xref_set_key(
                page.get_fonts()[0][0],
                "Encoding",
                "<< /BaseEncoding /WinAnsiEncoding /Differences [69 /Q] >>",
            )
        doc.save(source)


@pytest.mark.parametrize(
    "scenario",
    [
        "crop",
        "crop-bottom",
        "actual-text",
        "clip-right",
        "clip-top",
        "white",
        "vector",
        "stroke",
        "annotation",
        "raster",
        "blend",
        "zero",
        "faded",
        "invisible",
        "duplicate",
        "font",
        "ink",
        "tracking",
        "condensed",
        "shear",
        "differences",
    ],
)
def test_consent_cannot_override_unsafe_format_or_visibility(tmp_path, scenario):
    source = tmp_path / "unsafe.pdf"
    unsafe(source, scenario)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        if scenario == "zero":
            # Zero-opacity text is no longer offered for selection. Still
            # exercise both engine entry points with the actual hidden box.
            view, _ = session.render(0, 1)
            assert view["words"] == [] and view["layer_warning"]
            target = session.doc[0].get_text("words")[0]
        else:
            target = words(session)[0]
        if scenario == "differences":
            assert [w[4] for w in words(session)] == ["TARGQT", "KQPT", "EDIT"]
        elif scenario in {"crop", "clip-right"}:
            assert target[4] == "TARG"
        else:
            assert target[4] == "TARGET"
        before = session.state()
        content = session.doc[0].read_contents()
        with pytest.raises(ValueError):
            session.text_preview(0, [target[:4]], "EDIT", Event(), allow_substitute=True)
        with pytest.raises(ValueError):
            replace(session, target, allow_substitute=True)
        assert session.state() == before
        assert session.doc[0].read_contents() == content
    assert source.read_bytes() == original and not list(tmp_path.rglob("*.dpapi"))


def test_standard_font_without_encoding_and_repeated_stream_slots(tmp_path):
    """The two visual uses of a literal Tj reference exactly the same stream object."""
    source, out = tmp_path / "no-encoding.pdf", tmp_path / "saved.pdf"

    def add(data):
        ref = doc.get_new_xref()
        doc.update_object(ref, "<<>>")
        doc.update_stream(ref, data)
        return ref

    with pdf.open() as doc:
        page = doc.new_page(width=500, height=240)
        font = page.insert_font(fontname="helv")
        doc.update_object(font, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
        body = add(b"% [(TARGET)] TJ /foo /bar\nq BT /helv 16 Tf 40 150 Td (TARGET) Tj ET Q\n")
        shift = add(b"q 1 0 0 1 0 -75 cm\n")
        end = add(b"Q\nq BT /helv 16 Tf 40 30 Td (Memo: [\\(TARGET\\)] TJ) Tj ET Q\n")
        array = doc.get_new_xref()
        doc.update_object(array, f"[{body} 0 R {shift} 0 R {body} 0 R {end} 0 R]")
        doc.xref_set_key(page.xref, "Contents", f"{array} 0 R")
        doc.save(source)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        first, second = [w for w in words(session) if w[4] == "TARGET"]
        assert first[1] < second[1]
        for ambiguous in ("é", "'Q'"):
            with pytest.raises(ValueError):
                replace(session, second, ambiguous, allow_substitute=True)
        info, _ = session.text_preview(0, [second[:4]], "EDIT", Event())
        assert info["font"] == "Helvetica" and info["size"] == pytest.approx(16)
        assert not session.state()["dirty"] and not list(tmp_path.rglob("*.dpapi"))
        replace(session, second)
        with pytest.raises(ValueError):
            replace(session, second, "GO")  # The four-letter replacement has a smaller box.
        replace(session, words(session)[1], "GO")
        session.save(out, Event())
    page = PdfReader(out, strict=True).pages[0]
    assert page.extract_text().split() == ["TARGET", "GO", "Memo:", "[(TARGET)]", "TJ"]
    assert "/Encoding" not in page["/Resources"]["/Font"]["/helv"]
    before, after = pixels(source)[0], pixels(out)[0]
    diff = ImageChops.difference(before, after).getbbox()
    assert diff and 80 <= diff[0] < diff[2] <= 211 and 295 <= diff[1] < diff[3] <= 340
    assert source.read_bytes() == original


@pytest.mark.parametrize("symbol", list("¯±µ·÷"))
def test_ambiguous_standard_font_widths_cannot_shift_the_next_word(tmp_path, symbol):
    source = tmp_path / "measurements.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=500, height=240)
        page.insert_text((40, 90), "Batch 2025 open", fontsize=16)
        page.insert_text((40, 150), f"Batch 10{symbol}g open", fontsize=16, fontname="tiro")
        doc.save(source)
    with closing(Session(source)) as session:
        _, normal, _, _, ambiguous, _ = words(session)
        assert normal[4] == "2025" and ambiguous[4] == f"10{symbol}g"
        # Check entering and removing a disputed glyph. The ambiguity affects
        # both the new width and the advance that the rewrite compensates for.
        for word, value in [(normal, symbol), (ambiguous, "1")]:
            with pytest.raises(ValueError):
                replace(session, word, value, allow_substitute=True)
        assert not session.state()["dirty"] and not list(tmp_path.rglob("*.dpapi"))


def test_pdfium_advance_sweep_has_no_unguarded_discrepancies():
    """Measure a trailing Z's origin after each printable WinAnsi glyph at 20 pt."""
    api = pdfium.raw
    for face in sorted(set(pdf.Base14_fontnames) - {"Symbol", "ZapfDingbats"}):
        font = pdf.Font(fontname=face)
        glyphs = {}
        for code in range(32, 256):
            ch = bytes([code]).decode("cp1252", "ignore")
            if ch and ch.isprintable() and font.has_glyph(ord(ch)):
                glyphs[code] = ch
        with pdf.open() as doc:
            page = doc.new_page(width=180, height=9000)
            page.insert_font(fontname=face)
            rows = [
                f"BT /{face} 20 Tf 1 0 0 1 20 {8800 - 30 * i} Tm <{code:02X}5A> Tj ET\n"
                for i, code in enumerate(glyphs)
            ]
            ref = doc.get_new_xref()
            doc.update_object(ref, "<<>>")
            doc.update_stream(ref, "".join(rows).encode("ascii"))
            doc.xref_set_key(page.xref, "Contents", f"{ref} 0 R")
            raw = doc.tobytes()
        positions = {}
        with pdfium.PdfDocument(raw) as doc:
            text = doc[0].get_textpage()
            for index in range(text.count_chars()):
                if api.FPDFText_GetUnicode(text, index) == ord("Z"):
                    x, y = c_double(), c_double()
                    assert api.FPDFText_GetCharOrigin(text, index, x, y)
                    positions[round((8800 - y.value) / 30)] = round((x.value - 20) * 50)
        assert len(positions) == len(glyphs)
        differences = {}
        for row, (code, ch) in enumerate(glyphs.items()):
            width = round(pdfmetrics.stringWidth(ch, face, 1000))
            assert width == round(font.text_length(ch, fontsize=1000))
            if positions[row] != width:
                differences[f"{code:02X}"] = (width, positions[row])
        print(face, len(glyphs), differences)
        known = set() if face.startswith("Courier") else {"AF", "B1", "B5", "B7", "F7"}
        assert set(differences) <= known


def test_substitution_requires_boolean_true_and_is_local_on_recovery(tmp_path):
    face = "TimesNewRomanPS-BoldItalicMT"
    source, out = tmp_path / "alias.pdf", tmp_path / "saved.pdf"
    with pdf.open() as doc:
        first = doc.new_page(width=500, height=240)
        first.insert_text((40, 90), "Batch 2025 open", fontsize=16, color=(0.1, 0.2, 0.4))
        doc.xref_set_key(first.get_fonts()[0][0], "BaseFont", f"/{face}")
        parent = int(doc.xref_get_key(first.xref, "Parent")[1].split()[0])
        resources = doc.xref_get_key(first.xref, "Resources")[1]
        doc.xref_set_key(parent, "Resources", resources)
        [stream] = first.get_contents()
        second = doc.new_page(width=500, height=240)
        doc.xref_set_key(second.xref, "Contents", f"{stream} 0 R")
        for page in doc:
            res = doc.xref_get_key(page.xref, "Resources")[1]
            doc.update_object(
                page.xref, doc.xref_object(page.xref).replace(f"/Resources {res}", "")
            )
        doc.save(source)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        target = words(session)[1]
        info = session.text_info(0, [target[:4]], Event())
        assert info["font"] == face and info["replacement_font"] == "Times-BoldItalic"
        assert info["warning"]
        with pytest.raises(ValueError):
            replace(session, target, "2027")
        for consent in (None, False, 1, "false", [True]):
            with pytest.raises(ValueError):
                session.text_preview(0, [target[:4]], "2027", Event(), allow_substitute=consent)
            with pytest.raises(ValueError):
                replace(session, target, "2027", allow_substitute=consent)
        assert not session.state()["dirty"] and not list(tmp_path.rglob("*.dpapi"))
        replace(session, target, "2027", allow_substitute=True)
    with closing(Session(source)) as session:
        [record] = session.journal.scan()
        session.recover(record["id"], Event())
        session.save(out, Event())
    expected = tmp_path / "reference.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=500, height=240)
        page.insert_text(
            (40, 90), "Batch 2027 open", fontsize=16, fontname="tibi", color=(0.1, 0.2, 0.4)
        )
        doc.save(expected)
    _, sibling = pixels(source)
    after, restored = pixels(out)
    compare(sibling, restored)
    compare(after, pixels(expected)[0])
    with pdf.open(out) as doc:
        assert [span["font"] for span in doc[0].get_texttrace()] == [face, "Times-BoldItalic", face]
        assert {font[3] for font in doc[1].get_fonts()} == {face}
    assert [p.extract_text().split() for p in PdfReader(out, strict=True).pages] == [
        ["Batch", "2027", "open"],
        ["Batch", "2025", "open"],
    ]
    assert source.read_bytes() == original


def repeated(path, middle, color):
    """One stream, two owners, a renamed Courier font and a conflicting live alias."""
    with pdf.open() as doc:
        first = doc.new_page(width=500, height=240)
        first.insert_text(
            (40, 90), f"CODE {middle} CODE", fontname="cour", fontsize=16, color=color
        )
        first.insert_text((40, 160), "EDIT", fontname="helv", fontsize=16)
        owner = int(doc.xref_get_key(first.xref, "Resources")[1].split()[0])
        courier, helvetica = first.get_fonts()
        doc.xref_set_key(owner, "Font/Profile1", f"{courier[0]} 0 R")
        doc.xref_set_key(owner, "Font/cour", f"{helvetica[0]} 0 R")
        top, bottom = first.get_contents()
        doc.update_stream(top, doc.xref_stream(top).replace(b"/cour", b"/Profile#31"))
        doc.update_stream(bottom, doc.xref_stream(bottom).replace(b"/helv", b"/cour"))
        second = doc.new_page(width=500, height=240)
        doc.xref_set_key(second.xref, "Resources", f"{owner} 0 R")
        doc.xref_set_key(second.xref, "Contents", f"[{top} 0 R {bottom} 0 R]")
        doc.save(path)
    return path


@pytest.mark.parametrize("color", [(0.3,), (0.2, 0.6, 0.7, 0.1)])
def test_middle_token_keeps_ink_face_baseline_and_other_owner(tmp_path, color):
    source = repeated(tmp_path / "three.pdf", "CODE", color)
    expected = repeated(tmp_path / "expected.pdf", "EDIT", color)
    original = source.read_bytes()
    out = tmp_path / "saved.pdf"
    with closing(Session(source)) as session:
        a, b, c = [w for w in words(session) if w[4] == "CODE"]
        replace(session, b)
        names = [w[4] for w in words(session)]
        assert names == ["CODE", "EDIT", "CODE", "EDIT"]
        left, right = [w[:4] for w in words(session) if w[4] == "CODE"]
        assert left == pytest.approx(a[:4], abs=0.001)
        assert right == pytest.approx(c[:4], abs=0.001)
        session.save(out, Event())
    changed, untouched = pixels(out)
    compare(changed, pixels(expected)[0])
    compare(untouched, pixels(source)[1])
    reader = PdfReader(out, strict=True)
    assert reader.pages[0].extract_text().split() == names
    fills = [
        (tuple(map(float, args)), op)
        for args, op in reader.pages[0].get_contents().operations
        if op in (b"g", b"k", b"rg")
    ]
    assert (color, b"g" if len(color) == 1 else b"k") in fills
    assert source.read_bytes() == original


def test_resizing_middle_word_reuses_escaped_resource_and_restores_size(tmp_path):
    ink = (0.2, 0.6, 0.7, 0.1)
    source = repeated(tmp_path / "three.pdf", "CODE", ink)
    expected = tmp_path / "reference.pdf"
    out = tmp_path / "saved.pdf"
    # Independent absolute positions for the five Courier letters in four cells.
    with pdf.open() as doc:
        page = doc.new_page(width=500, height=240)
        for x, text, size in [(40, "CODE", 16), (88, "EIGHT", 12.8), (136, "CODE", 16)]:
            page.insert_text((x, 90), text, fontsize=size, fontname="cour", color=ink)
        page.insert_text((40, 160), "EDIT", fontsize=16, fontname="helv")
        doc.save(expected)
    with closing(Session(source)) as session:
        target = words(session)[1]
        info, _ = session.text_preview(0, [target[:4]], "EIGHT", Event())
        assert info["font"] == "Courier" and info["size"] == pytest.approx(12.8)
        replace(session, target, "EIGHT")
        session.save(out, Event())
    changed, second = pixels(out)
    compare(changed, pixels(expected)[0])
    compare(second, pixels(source)[1])
    assert PdfReader(out, strict=True).pages[0].extract_text().split() == [
        "CODE",
        "EIGHT",
        "CODE",
        "EDIT",
    ]


@pytest.mark.parametrize("resources", ["omitted", "null-leaf", "null-parent"])
def test_inherited_font_declines_explicit_null_resources(tmp_path, resources):
    source = tmp_path / "inherited.pdf"
    expected = tmp_path / "reference.pdf"
    out = tmp_path / "result.pdf"
    for path, label in ((source, "TARGET"), (expected, "EDIT")):
        with pdf.open() as doc:
            page = doc.new_page(width=500, height=240)
            page.insert_text((40, 90), label, fontsize=16, fontname="tibi", color=(0.2, 0.7, 0.5))
            if path == source:
                value = doc.xref_get_key(page.xref, "Resources")[1]
                owner = int(value.split()[0])
                doc.xref_set_key(owner, "Font/Profile1", f"{page.get_fonts()[0][0]} 0 R")
                [ref] = page.get_contents()
                doc.update_stream(ref, doc.xref_stream(ref).replace(b"/tibi", b"/Profile1"))
                parent = int(doc.xref_get_key(page.xref, "Parent")[1].split()[0])
                doc.xref_set_key(parent, "Resources", value)
                if resources == "null-leaf":
                    doc.xref_set_key(page.xref, "Resources", "null")
                else:
                    body = doc.xref_object(page.xref).replace(f"/Resources {value}", "")
                    doc.update_object(page.xref, body)
                if resources == "null-parent":
                    middle = doc.get_new_xref()
                    doc.update_object(
                        middle,
                        f"<< /Type /Pages /Parent {parent} 0 R /Count 1 "
                        f"/Kids [{page.xref} 0 R] /Resources null >>",
                    )
                    doc.xref_set_key(page.xref, "Parent", f"{middle} 0 R")
                    doc.xref_set_key(parent, "Kids", f"[{middle} 0 R]")
            doc.save(path)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        [word] = words(session)
        assert session.doc[0].get_texttrace()[0]["font"] == "Times-BoldItalic"
        if resources == "omitted":
            replace(session, word)
            session.save(out, Event())
            compare(pixels(out)[0], pixels(expected)[0])
        else:
            with pytest.raises(ValueError):
                session.text_preview(0, [word[:4]], "EDIT", Event())
            with pytest.raises(ValueError):
                replace(session, word)
            assert not session.state()["dirty"] and not list(tmp_path.rglob("*.dpapi"))
    assert source.read_bytes() == original


def vera(path, word):
    font = "TextEdgeVera"
    if font not in pdfmetrics.getRegisteredFontNames():
        local = Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"
        pdfmetrics.registerFont(TTFont(font, str(local)))
    writer = Canvas(str(path), pagesize=(500, 240), invariant=True)
    writer.setFillColorRGB(0.125, 0.375, 0.875)
    writer.setFont(font, 16)
    writer.drawString(40, 150, word)
    writer.save()
    return path


def subset(page):
    [ref] = [f[0] for f in page.get_fonts() if f[2] == "TrueType" and "+BitstreamVera" in f[3]]
    return ref


def test_subset_nonascii_byte_round_trip_and_missing_glyph_are_atomic(tmp_path):
    source = vera(tmp_path / "vera.pdf", "TARGéT")
    expected = vera(tmp_path / "expected.pdf", "Café")
    original = source.read_bytes()
    out = tmp_path / "saved.pdf"
    with closing(Session(source)) as session:
        embedded = session.doc.extract_font(subset(session.doc[0]))[3]
        assert embedded
        [word] = words(session)
        assert word[4] == "TARGéT"
        replace(session, word, "Café")
        edit(session, "rotate", angle=90)
        edit(session, "undo")
        before = session.state()
        [journal] = tmp_path.rglob("*.dpapi")
        raw = journal.read_bytes()
        [current] = words(session)
        assert current[4] == "Café"
        for consent in (False, True, 1, "false"):
            with pytest.raises(ValueError):
                replace(session, current, "Ü", allow_substitute=consent)
            assert session.state() == before and journal.read_bytes() == raw
        edit(session, "redo")
        assert session.doc[0].rotation == 90
        edit(session, "undo")
    with closing(Session(source)) as session:
        [record] = session.journal.scan()
        session.recover(record["id"], Event())
        session.save(out, Event())
    with pdf.open(out) as doc:
        assert doc.extract_font(subset(doc[0]))[3] == embedded
    assert PdfReader(out, strict=True).pages[0].extract_text().strip() == "Café"
    compare(pixels(out)[0], pixels(expected)[0])
    assert source.read_bytes() == original


def test_swapped_subset_mapping_cannot_claim_the_wrong_glyph(tmp_path):
    clean = vera(tmp_path / "vera.pdf", "TARGET")
    source = tmp_path / "mapped.pdf"
    with pdf.open(clean) as doc:
        cmap = int(doc.xref_get_key(subset(doc[0]), "ToUnicode")[1].split()[0])
        data = doc.xref_stream(cmap)
        assert b"<49> <0049>" in data and b"<4A> <004A>" in data
        # Vera's uppercase I and J have identical advance widths.
        data = data.replace(b"<49> <0049>", b"<49> <004A>")
        doc.update_stream(cmap, data.replace(b"<4A> <004A>", b"<4A> <0049>"))
        doc.save(source)
    with closing(Session(source)) as session:
        [word] = words(session)
        assert word[4] == "TARGET"
        with pytest.raises(ValueError):
            replace(session, word, "EDIT", allow_substitute=True)
        assert not session.state()["dirty"]


@pytest.mark.parametrize("change", ["word", "ink"])
def test_recovery_rejects_equal_box_with_changed_original(tmp_path, change):
    # Simulate a stale operation during candidate replay. The journal itself
    # is legitimately written for the target file so the replay check runs.
    donor = repeated(tmp_path / "donor.pdf", "CODE", (0.2,))
    target = repeated(
        tmp_path / "different.pdf",
        "DONE" if change == "word" else "CODE",
        (0.7,) if change == "ink" else (0.2,),
    )
    original = target.read_bytes()
    with closing(Session(donor)) as session:
        word = words(session)[1]
        replace(session, word, "NOTE")
        [prepared] = session.past
        edit(session, "undo")
    with closing(Session(target)) as session:
        assert words(session)[1][:4] == word[:4]
        session.journal.write([prepared])
    [file] = tmp_path.rglob("*.dpapi")
    checkpoint = file.read_bytes()
    with closing(Session(target)) as session:
        [record] = session.journal.scan()
        before = session.state()
        with pytest.raises(ValueError, match="changed since"):
            session.recover(record["id"], Event())
        assert session.state() == before and file.read_bytes() == checkpoint
    assert target.read_bytes() == original


def test_pre_style_journal_keeps_legacy_result_through_undo_redo(tmp_path):
    source = tmp_path / "legacy.pdf"
    out = tmp_path / "saved.pdf"
    expected = tmp_path / "legacy-result.pdf"
    for path, text, face, ink in [
        (source, "ORDER", "cobo", (0.2, 0.5, 0.75)),
        (expected, "EDIT", "helv", None),
    ]:
        with pdf.open() as doc:
            page = doc.new_page(width=500, height=240)
            page.insert_text((40, 90), text, fontsize=16, fontname=face, color=ink)
            doc.save(path)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        [word] = words(session)
        box = word[:4]
        # Build the old record explicitly, without asking today's prepare() for defaults.
        session.journal.write(
            [dict(kind="replace", page=0, rects=[box], value="EDIT", box=box, size=16, baseline=90)]
        )
    with closing(Session(source)) as session:
        [record] = session.journal.scan()
        session.recover(record["id"], Event())
        assert [w[4] for w in words(session)] == ["EDIT"]
        edit(session, "undo")
        assert [w[4] for w in words(session)] == ["ORDER"]
        edit(session, "redo")
        session.save(out, Event())
    compare(pixels(out)[0], pixels(expected)[0])
    assert source.read_bytes() == original
