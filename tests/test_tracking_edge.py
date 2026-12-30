"""Validate displayed character spacing independently of the PDF text matrix."""

from contextlib import closing
from ctypes import c_double
from hashlib import sha256
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core.engine import Session
from tests.test_text_edge import vera


def ticket(path, *, tc=0.25, cm=2, tm=1, angle=0, form="line", solo=False, size=16):
    """Produce Courier at PDF origin (40, 150) under two independent scales."""
    text = {
        "line": "(PRE CODE POST) Tj",
        "array": "[(PRE ) 0 (CODE) 0 ( POST)] TJ",
        "tail": "(PRE CODE) Tj ( POST) Tj",
    }[form]
    if solo:
        text = "(A POST) Tj"
    # Tc precedes BT, and END is a later operand with no absolute positioning.
    command = (
        f"q {cm} 0 0 {cm} 20 30 cm {tc} Tc BT /cour {size / (cm * tm)} Tf "
        f"{tm} 0 0 {tm} {20 / cm} {120 / cm} Tm {text} ( END) Tj ET Q"
    )
    with pdf.open() as doc:
        page = doc.new_page(width=500, height=240)
        page.insert_font(fontname="cour")
        stream = doc.get_new_xref()
        doc.update_object(stream, "<<>>")
        doc.update_stream(stream, command.encode("ascii"))
        doc.xref_set_key(page.xref, "Contents", f"{stream} 0 R")
        page.set_rotation(angle)
        doc.save(path)
    return path


def edit(session, kind, **opts):
    return session.edit(kind, 0, Event(), lambda *_: None, **opts)


def box(session, label):
    [bounds] = [w[:4] for w in session.render(0, 1)[0]["words"] if w[4] == label]
    return [bounds]


def glyphs(path):
    """PDFium gives unrotated page coordinates. Sort by x for the 180° case."""
    result = []
    api = pdfium.raw
    with pdfium.PdfDocument(path) as doc:
        text = doc[0].get_textpage()
        for i in range(text.count_chars()):
            ch = chr(api.FPDFText_GetUnicode(text, i))
            if ch.isspace():
                continue
            x, y = c_double(), c_double()
            assert api.FPDFText_GetCharOrigin(text, i, x, y)
            result.append((x.value, y.value, ch))
    return sorted(result)


def verify(path, output, value, spacing, size=16):
    before = glyphs(path)
    after = glyphs(output)
    assert "".join(g[2] for g in after) == f"PRE{value}POSTEND"
    # Measure every unaffected glyph, including the later text-showing command.
    for old, new in zip(before[:3] + before[-7:], after[:3] + after[-7:], strict=True):
        assert new[:2] == pytest.approx(old[:2], abs=0.002)
    for i, new in enumerate(after[3:-7]):
        x = before[3][0] + i * (0.6 * size + spacing)
        assert new[:2] == pytest.approx((x, 150), abs=0.002)
    page = PdfReader(output, strict=True).pages[0]
    assert page.extract_text().split() == ["PRE", value, "POST", "END"]
    assert page.rotation == PdfReader(path, strict=True).pages[0].rotation


@pytest.mark.parametrize(
    ("cm", "tm", "tc", "angle", "form", "options"),
    [
        (2, 1, 0.25, 0, "line", {}),
        (1, 2, -0.25, 90, "array", {"spacing": None}),
        (0.5, 1, 1, 180, "tail", {"spacing": 0}),
        (0.5, 2, 0.25, 270, "array", {"spacing": -0.55}),
        (2, 1, -0.25, 90, "tail", {"spacing": 0.96}),
    ],
)
def test_page_point_spacing_and_compensation(tmp_path, cm, tm, tc, angle, form, options):
    path = ticket(tmp_path / "ticket.pdf", cm=cm, tm=tm, tc=tc, angle=angle, form=form)
    original = path.read_bytes()
    out = tmp_path / "edited.pdf"
    old = tc * cm * tm
    new = old if options.get("spacing") is None else options["spacing"]
    with closing(Session(path)) as session:
        rects = box(session, "CODE")
        info = session.text_info(0, rects, Event())
        assert (info["size"], info["spacing"]) == pytest.approx((16, old))
        before = session.state()
        preview, _ = session.text_preview(0, rects, "AX", Event(), **options)
        assert (preview["size"], preview["spacing"]) == pytest.approx((16, new))
        assert session.state() == before and not list(tmp_path.rglob("*.dpapi"))
        edit(session, "replace", rects=rects, value="AX", **options)
        assert session.text_info(0, box(session, "AX"), Event())["spacing"] == pytest.approx(new)
        assert session.text_info(0, box(session, "POST"), Event())["spacing"] == pytest.approx(old)
        session.save(out, Event())
    verify(path, out, "AX", new)
    assert path.read_bytes() == original


def test_spacing_checked_against_fitted_size_without_losing_branch(tmp_path):
    path = ticket(tmp_path / "scaled.pdf", cm=0.5, tc=1, form="array")
    original = path.read_bytes()
    out = tmp_path / "edited.pdf"
    with closing(Session(path)) as session:
        edit(session, "rotate", angle=90)
        edit(session, "rotate", angle=90)
        edit(session, "undo")
        rects = box(session, "CODE")
        before = session.state()
        [journal] = tmp_path.rglob("*.dpapi")
        checkpoint = journal.read_bytes()
        for invalid in [
            False,
            True,
            "0",
            [],
            {},
            10**400,
            float("inf"),
            float("nan"),
            -0.9601,
            0.9601,
        ]:
            with pytest.raises(ValueError):
                session.text_preview(0, rects, "AX", Event(), spacing=invalid)
            with pytest.raises(ValueError):
                edit(session, "replace", rects=rects, value="AX", spacing=invalid)
            assert before == session.state() and journal.read_bytes() == checkpoint
        for excessive in (-0.95, 0.95):
            # Legal for the starting size, too large for five fitted letters.
            with pytest.raises(ValueError):
                edit(session, "replace", rects=rects, value="EIGHT", spacing=excessive)
            assert before == session.state() and journal.read_bytes() == checkpoint
        edit(session, "redo")
        assert session.doc[0].rotation == 180
        edit(session, "undo")
        edit(session, "undo")
        rects = box(session, "CODE")
        preview, _ = session.text_preview(0, rects, "EIGHT", Event())
        assert preview["spacing"] == pytest.approx(0.5)
        assert 0.5 / 0.06 <= preview["size"] < 16
        edit(session, "replace", rects=rects, value="EIGHT")
        session.save(out, Event())
    verify(path, out, "EIGHT", 0.5, preview["size"])
    assert path.read_bytes() == original


def test_old_excessive_spacing_cannot_be_silently_normalised(tmp_path):
    path = ticket(tmp_path / "excessive.pdf", cm=1, tc=2)
    with closing(Session(path)) as session:
        rects = box(session, "CODE")
        with pytest.raises(ValueError):
            session.text_info(0, rects, Event())
        with pytest.raises(ValueError):
            edit(session, "replace", rects=rects, value="AX", spacing=0)
        assert not session.state()["dirty"] and not list(tmp_path.rglob("*.dpapi"))


def test_exact_six_percent_inclusive_on_both_sides_of_zero(tmp_path):
    path = ticket(tmp_path / "limit.pdf", size=11, cm=1, tc=0.66)
    output = tmp_path / "edited.pdf"
    with closing(Session(path)) as session:
        rects = box(session, "CODE")
        assert session.text_info(0, rects, Event())["spacing"] == pytest.approx(0.66)
        with pytest.raises(ValueError):
            edit(session, "replace", rects=rects, value="AX", spacing=-0.660001)
        edit(session, "replace", rects=rects, value="AX", spacing=-0.66)
        session.save(output, Event())
    verify(path, output, "AX", -0.66, size=11)


@pytest.mark.parametrize("tc", [0, 0.25])
def test_embedded_fractional_metrics_cannot_shift_following_labels(tmp_path, tc):
    # ReportLab Vera's I is 294.9219 thousandths of an em. The pinned MuPDF
    # and PDFium builds advance it by 295 and 294 respectively.
    label = "CODE" * 4
    sample = vera(tmp_path / "vera.pdf", f"PRE {label} POST END")
    path = tmp_path / "labels.pdf"
    output = tmp_path / "reordered.pdf"
    with pdf.open(sample) as doc:
        if tc:
            [ref] = doc[0].get_contents()
            content = doc.xref_stream(ref)
            assert b"(PRE" in content
            doc.update_stream(ref, content.replace(b"(PRE", b".25 Tc (PRE"))
        doc.save(path)
    original = path.read_bytes()
    with closing(Session(path)) as session:
        rects = box(session, label)
        assert session.text_info(0, rects, Event())["spacing"] == pytest.approx(tc)
        for options in ({}, {"spacing": 0}, {"spacing": 0.4}):
            with pytest.raises(ValueError):
                session.text_preview(0, rects, "I" * 16, Event(), **options)
            with pytest.raises(ValueError):
                edit(session, "replace", rects=rects, value="I" * 16, **options)
            assert not session.state()["dirty"] and not list(tmp_path.rglob("*.dpapi"))
        # A permutation has the same total advance in every renderer. Decrease
        # tracking so that the four groups still fit without a font resize.
        edit(session, "replace", rects=rects, value="DECO" * 4, spacing=-0.1)
        session.save(output, Event())
    before, after = glyphs(path), glyphs(output)
    assert "".join(g[2] for g in after) == "PRE" + "DECO" * 4 + "POSTEND"
    for old, new in zip(before[-7:], after[-7:], strict=True):
        assert new[:2] == pytest.approx(old[:2], abs=0.002)
    assert path.read_bytes() == original


def test_legacy_journal_then_spacing_only_edit_replays(tmp_path):
    path = ticket(tmp_path / "ticket.pdf", tc=0)
    original = path.read_bytes()
    output = tmp_path / "saved.pdf"
    with closing(Session(path)) as session:
        [bounds] = box(session, "CODE")
        # The 7f1292a operation and appearance shape intentionally lacks spacing.
        legacy = dict(
            kind="replace",
            page=0,
            format_version=1,
            rects=[bounds],
            box=bounds,
            source_text=sha256(b"CODE").hexdigest(),
            value="BEND",
            appearance=dict(
                font="Courier", original="Courier", size=16, baseline=90, color=[0, 0, 0]
            ),
            selection=[[*bounds, "BEND", 0, 0, 1]],
        )
        session.journal.write([legacy])
    with closing(Session(path)) as session:
        [record] = session.journal.scan()
        session.recover(record["id"], Event())
        rects = box(session, "BEND")
        with pytest.raises(ValueError):
            edit(session, "replace", rects=rects, value="BEND", spacing=0)
        edit(session, "replace", rects=rects, value="BEND", spacing=-0.4)
        assert session.past[-1]["format_version"] > 1
    with closing(Session(path)) as session:
        [record] = session.journal.scan()
        session.recover(record["id"], Event())
        edit(session, "undo")
        assert session.text_info(0, box(session, "BEND"), Event())["spacing"] == 0
        edit(session, "undo")
        assert box(session, "CODE") == [bounds]
        edit(session, "redo")
        edit(session, "redo")
        session.save(output, Event())
    verify(path, output, "BEND", -0.4)
    assert path.read_bytes() == original


def test_unsafe_legacy_fractional_widths_preserve_the_checkpoint(tmp_path):
    label = "CODE" * 4
    path = vera(tmp_path / "legacy.pdf", f"PRE {label} POST END")
    with closing(Session(path)) as session:
        [bounds] = box(session, label)
        face = "BitstreamVeraSans-Roman"
        session.journal.write(
            [
                dict(
                    kind="replace",
                    page=0,
                    format_version=1,
                    rects=[bounds],
                    box=bounds,
                    source_text=sha256(label.encode()).hexdigest(),
                    value="I" * 16,
                    appearance=dict(
                        font=face, original=face, size=16, baseline=90, color=[0.125, 0.375, 0.875]
                    ),
                )
            ]
        )
    [file] = tmp_path.rglob("*.dpapi")
    checkpoint = file.read_bytes()
    with closing(Session(path)) as session:
        [record] = session.journal.scan()
        with pytest.raises(ValueError, match="widths"):
            session.recover(record["id"], Event())
        assert not session.state()["dirty"] and file.read_bytes() == checkpoint


def test_replay_declines_identical_box_when_only_source_spacing_changed(tmp_path):
    donor = ticket(tmp_path / "donor.pdf", tc=0.25, solo=True)
    path = ticket(tmp_path / "target.pdf", tc=0.15, solo=True)
    original = path.read_bytes()
    with closing(Session(donor)) as session:
        rects = box(session, "A")
        edit(session, "replace", rects=rects, value="B", spacing=0.1)
        [prepared] = session.past
        edit(session, "undo")
    with closing(Session(path)) as session:
        # A single letter has the same bounds at both spacings. Replay must
        # still verify the original advance before adjusting later letters.
        assert rects == box(session, "A")
        session.journal.write([prepared])
    [file] = tmp_path.rglob("*.dpapi")
    checkpoint = file.read_bytes()
    with closing(Session(path)) as session:
        [record] = session.journal.scan()
        before = session.state()
        with pytest.raises(ValueError):
            session.recover(record["id"], Event())
        assert session.state() == before and file.read_bytes() == checkpoint
    assert path.read_bytes() == original
