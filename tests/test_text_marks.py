"""Cross-check standard text markup with pypdf and PDFium at 144 dpi."""

from contextlib import closing
from math import ceil, floor
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import ImageChops
from pypdf import PdfReader
from reportlab.pdfbase.pdfmetrics import stringWidth

from core.engine import Session
from core.export import execute
from tests.test_highlight_user_unit import display
from tests.test_shared_markup import visual

CROP = (16, 18, 330, 198)
WORDS = (("RAIL", 42, 140), ("TUNNEL", 108, 140), ("FIELD", 59, 86))
TYPES = {"highlight": "/Highlight", "underline": "/Underline", "strikeout": "/StrikeOut"}
COMMENT = "Résumé (café) — São Paulo\n第七駅 & 工事 <確認>"


def report(path, angle, *, ambiguous=False, unit=1):
    with pdf.open() as doc:
        # Both sheets reference the same empty annotation array. A mutation
        # of that object would incorrectly place the mark on both sheets.
        refs = doc.get_new_xref()
        doc.update_object(refs, "[]")
        for i in range(2):
            page = doc.new_page(width=350, height=220)
            for label, x, baseline in WORDS:
                page.insert_text((x, 220 - baseline), label, fontsize=14)
            if ambiguous:
                page.insert_text((42, 80), "RIAL", fontsize=14)
            page.insert_text((208, 134), f"Station {i + 1}", fontsize=14)
            doc.xref_set_key(page.xref, "CropBox", "[" + " ".join(map(str, CROP)) + "]")
            doc.xref_set_key(page.xref, "Annots", f"{refs} 0 R")
            if i and unit != 1:
                doc.xref_set_key(page.xref, "UserUnit", str(unit))
            page.set_rotation(angle if i else 0)
        doc.save(path)


def bounds(word):
    # Base-14 Helvetica metrics give an independent reference in PDF coordinates.
    text, x, y = word
    return x, y - 14 * 0.299, x + stringWidth(text, "Helvetica", 14), y + 14 * 1.075


def selection(session, angle, words, unit=1):
    native = {w[4]: w[:4] for w in session.render(1, 1)[0]["words"]}
    for word in words:
        shown = [value * unit for value in display(bounds(word), CROP, angle)]
        assert native[word[0]] == pytest.approx(shown, abs=0.002)
    return [native[word[0]] for word in words]


def check_pixels(before, after, angle, mark, words, crop=CROP):
    assert before.size == after.size
    # Undo the PDF page rotation before comparing the baselines in the image.
    diff = ImageChops.difference(before, after).rotate(angle, expand=True)
    for word in words:
        left, top, right, bottom = display(bounds(word), crop, 0)
        x0, y0, x1, y1 = left * 2, top * 2, right * 2, bottom * 2
        # Highlights use rounded caps extending beyond both ends of the word.
        margin = ceil((y1 - y0) / 4) + 2 if mark == "highlight" else 2
        area = (floor(x0) - margin, floor(y0) - 2, ceil(x1) + margin, ceil(y1) + 2)
        changed = diff.crop(area).getbbox()
        assert changed, f"No visible {mark} on {word[0]}"
        first, y_start, last, y_end = changed
        assert last - first >= x1 - x0 - 2
        if mark == "highlight":
            assert y_end - y_start >= y1 - y0 - 2
        else:
            centre = (area[1] + (y_start + y_end) / 2 - y0) / (y1 - y0)
            assert y_end - y_start < (y1 - y0) / 4
            if mark == "underline":
                assert 0.72 <= centre <= 1
            else:
                assert 0.35 <= centre <= 0.65
        diff.paste((0, 0, 0), area)
    assert diff.getbbox() is None, "Paint changed outside selected words"


def verify(source, path, angle, mark, words, comment):
    with (
        closing(PdfReader(source, strict=True)) as old,
        closing(PdfReader(path, strict=True)) as new,
        closing(pdfium.PdfDocument(source)) as before,
        closing(pdfium.PdfDocument(path)) as after,
    ):
        assert len(old.pages) == len(new.pages) == len(after) == 2
        for i, page in enumerate(new.pages):
            assert page.rotation == old.pages[i].rotation == (angle if i else 0)
            assert tuple(page.cropbox) == CROP
            assert page.extract_text() == old.pages[i].extract_text()
            chosen = words if i == 1 else ()
            refs = page["/Annots"] if "/Annots" in page else []
            assert len(refs) == int(bool(chosen))
            if chosen:
                note = refs[0].get_object()
                assert note["/Subtype"] == TYPES[mark] and note["/AP"]["/N"].get_data()
                assert not int(note.get("/F", 0)) & (1 | 2 | 32)  # Invisible, Hidden, NoView
                assert note.get("/Contents", "") == comment
                assert not note.get("/T") and "/Popup" not in note and "/RC" not in note
                if "/P" in note:
                    assert note.raw_get("/P").idnum == page.indirect_reference.idnum
                points = list(map(float, note["/QuadPoints"]))
                assert len(points) == 8 * len(chosen)
                quads = sorted(points[j : j + 8] for j in range(0, len(points), 8))
                for quad, rect in zip(quads, sorted(map(bounds, chosen)), strict=True):
                    x, y, r, t = rect
                    assert quad == pytest.approx([x, t, r, t, x, y, r, y], abs=0.002)
            with closing(before[i]) as original, closing(after[i]) as saved:
                clean = visual(original, True)
                assert visual(saved, False).tobytes() == clean.tobytes()
                check_pixels(clean, visual(saved, True), page.rotation, mark, chosen)


def edit(session, kind, **opts):
    return session.edit(kind, 1, Event(), lambda *_: None, **opts)


@pytest.mark.parametrize("mark", TYPES)
@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_standard_marks_round_trip(tmp_path, mark, angle):
    source = tmp_path / "Reports.pdf"
    report(source, angle)
    original = source.read_bytes()
    words = WORDS if angle else WORDS[:1]
    opts = {"comment": COMMENT} if angle else {}
    with closing(Session(source)) as session:
        rects = selection(session, angle, words)
        state = edit(session, "markup", rects=rects, mark=mark, **opts)
        assert state["dirty"] and state["undo"] and not state["redo"]
        # A later change to the live selection must not alter a replayed mark.
        rects[0][0] += 13
        rects.clear()
        for operation in ("marked", "undo", "redo"):
            if operation != "marked":
                state = edit(session, operation)
                assert state["redo"] == (operation == "undo")
            target = tmp_path / f"{operation}.pdf"
            assert not session.save(target, Event())["dirty"]
            chosen = () if operation == "undo" else words
            verify(source, target, angle, mark, chosen, opts.get("comment", ""))
            assert source.read_bytes() == original


def test_markup_does_not_replace_existing_highlight_or_lose_comment_on_recovery(tmp_path):
    source, result = tmp_path / "Input.pdf", tmp_path / "Recovered.pdf"
    report(source, 90)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        first, *other = selection(session, 90, WORDS)
        edit(session, "highlight", rects=[first])
        edit(session, "markup", rects=other, mark="underline", comment=COMMENT)
    with closing(Session(source)) as reopened:
        (entry,) = reopened.journal.scan()
        assert reopened.recover(entry["id"], Event())["dirty"]
        reopened.save(result, Event())
    assert source.read_bytes() == original
    with closing(PdfReader(result, strict=True)) as saved:
        assert "/Annots" not in saved.pages[0] or not saved.pages[0]["/Annots"]
        notes = [ref.get_object() for ref in saved.pages[1]["/Annots"]]
        assert [(n["/Subtype"], n.get("/Contents", "")) for n in notes] == [
            ("/Highlight", ""),
            ("/Underline", COMMENT),
        ]


@pytest.mark.parametrize("mark", TYPES)
@pytest.mark.parametrize("turn", [90, 180, 270])
def test_intrinsic_text_turn_independent_of_page_rotation(tmp_path, mark, turn):
    source, output = tmp_path / "Map.pdf", tmp_path / "Route.pdf"
    word = ("NORTHBOUND", 200, 200)
    # Centre the text's baseline origin on a square page. Its own turn is
    # counterclockwise, whereas the page's /Rotate is clockwise.
    with pdf.open() as doc:
        page = doc.new_page(width=400, height=400)
        page.insert_text((200, 200), "NORTHBOUND 70", fontsize=14, rotate=turn)
        page.set_rotation(90)
        doc.save(source)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        words = session.render(0, 1)[0]["words"]
        box = next(w[:4] for w in words if w[4] == word[0])
        session.edit("markup", 0, Event(), lambda *_: None, rects=[box], mark=mark)
        session.save(output, Event())
    assert source.read_bytes() == original
    # Derive oriented quad points by rotating each original PDF-coordinate
    # corner about the baseline origin. Never use the editor's own inverse.
    left, bottom, right, top = bounds(word)
    expected = []
    for x, y in ((left, top), (right, top), (left, bottom), (right, bottom)):
        for _ in range(turn // 90):
            x, y = 400 - y, x
        expected.extend((x, y))
    with closing(PdfReader(output, strict=True)) as reader:
        page = reader.pages[0]
        assert page.rotation == 90
        (ref,) = page["/Annots"]
        assert ref.get_object()["/Subtype"] == TYPES[mark]
        points = ref.get_object()["/QuadPoints"]
        assert list(map(float, points)) == pytest.approx(expected, abs=0.002)
    with (
        closing(pdfium.PdfDocument(source)) as before,
        closing(pdfium.PdfDocument(output)) as after,
        closing(before[0]) as old,
        closing(after[0]) as new,
    ):
        clean = visual(old, True)
        assert clean.tobytes() == visual(new, False).tobytes()
        check_pixels(clean, visual(new, True), 90 - turn, mark, [word], (0, 0, 400, 400))


def test_diagonal_word_cannot_be_marked_as_a_horizontal_box(tmp_path):
    source = tmp_path / "Slope.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=300, height=200)
        origin = pdf.Point(55, 135)
        page.insert_text(origin, "ASCENDING", fontsize=14, morph=(origin, pdf.Matrix(27)))
        doc.save(source)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        (word,) = session.render(0, 1)[0]["words"]
        assert word[4] == "ASCENDING"
        initial = session.state()
        for mark in TYPES:
            with pytest.raises(ValueError):
                session.edit("markup", 0, Event(), lambda *_: None, rects=[word[:4]], mark=mark)
        assert session.state() == initial
    assert source.read_bytes() == original


@pytest.mark.parametrize(
    ("angle", "unit", "mark", "comment"),
    [
        (90, 1.25, "highlight", "Prix\xa0total"),
        (180, 1.5, "strikeout", "  Café — entrée \U0001f686  "),
        (270, 2, "underline", "Cafe\u0301\n第七駅 \U00020000"),
    ],
)
def test_scaled_markup_follows_unsaved_page_through_export_and_duplicate(
    tmp_path, angle, unit, mark, comment
):
    source, saved = tmp_path / "Input.pdf", tmp_path / "Copy.pdf"
    extracted, duplicate = tmp_path / "Selected.pdf", tmp_path / "Duplicate.pdf"
    parts = tmp_path / "Parts"
    report(source, angle, unit=unit)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        boxes = selection(session, angle, WORDS, unit)
        state = edit(session, "markup", rects=boxes, mark=mark, comment=comment)
        (journal,) = tmp_path.rglob("*.dpapi")
        checkpoint = journal.read_bytes()
        execute(
            "export",
            session,
            Event(),
            lambda *_: None,
            fmt="pdf",
            path=str(extracted),
            first=1,
            last=2,
        )
        execute("split", session, Event(), lambda *_: None, path=str(parts), chunk_size=1)
        assert session.state() == state and journal.read_bytes() == checkpoint
        session.save(saved, Event())
        edit(session, "duplicate")
        session.save(duplicate, Event())
    assert source.read_bytes() == original
    verify(source, saved, angle, mark, WORDS, comment)
    with (
        closing(PdfReader(saved, strict=True)) as reference,
        closing(pdfium.PdfDocument(saved)) as expected,
    ):
        for path, indices in (
            (extracted, (1,)),
            (parts / "Pages-001.pdf", (0,)),
            (parts / "Pages-002.pdf", (1,)),
            (duplicate, (0, 1, 1)),
        ):
            with (
                closing(PdfReader(path, strict=True)) as reader,
                closing(pdfium.PdfDocument(path)) as actual,
            ):
                assert len(reader.pages) == len(actual) == len(indices)
                for i, old in enumerate(indices):
                    page = reader.pages[i]
                    assert page.extract_text() == reference.pages[old].extract_text()
                    assert page.rotation == (angle if old else 0)
                    assert float(page.get("/UserUnit", 1)) == (unit if old else 1)
                    if old:
                        (ref,) = page["/Annots"]
                        note = ref.get_object()
                        assert note["/Contents"] == comment and note["/Subtype"] == TYPES[mark]
                        assert (
                            note["/QuadPoints"]
                            == reference.pages[old]["/Annots"][0].get_object()["/QuadPoints"]
                        )
                        if "/P" in note:
                            assert note.raw_get("/P") == page.indirect_reference
                    else:
                        assert "/Annots" not in page or not page["/Annots"]
                    with closing(expected[old]) as left, closing(actual[i]) as right:
                        assert visual(left, True).tobytes() == visual(right, True).tobytes()


def test_invalid_or_cancelled_request_does_not_advance_history(tmp_path):
    source = tmp_path / "Input.pdf"
    report(source, 0)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        valid, other, _ = selection(session, 0, WORDS)
        edit(session, "markup", rects=[valid], mark="strikeout", comment="")
        state = edit(session, "undo")
        pixels = session.render(1, 1)[1]
        x, y, r, b = other
        bad = [
            None,
            [],
            [valid, valid],
            [valid, [x, y, r]],
            [[x, y, x, b]],
            [[r, y, x, b]],
            [[x, y, float("nan"), b]],
            [[x, y, r, float("inf")]],
            [[-1, y, r, b]],
            [[x, y, r, 201]],
            [[x, y, r - 5, b]],
            [[25, 90, 35, 105]],
        ]
        for rects in bad:
            with pytest.raises(ValueError):
                edit(session, "markup", rects=rects, mark="highlight")
        for control in ("\x00", "\t", "\r", "\f", "\x7f", "\x85"):
            with pytest.raises(ValueError):
                edit(
                    session, "markup", rects=[valid], mark="underline", comment="A" + control + "B"
                )
        with pytest.raises(ValueError):
            edit(session, "markup", rects=[valid], mark="unsupported")
        stop = Event()
        stop.set()
        with pytest.raises(InterruptedError):
            session.edit("markup", 1, stop, lambda *_: None, rects=[other], mark="underline")
        assert session.state() == state and state["redo"]
        assert session.render(1, 1)[1] == pixels
        assert not list(tmp_path.rglob("*.dpapi"))
        assert edit(session, "redo")["dirty"]
    assert source.read_bytes() == original


def test_overlaid_words_with_identical_bounds_are_ambiguous(tmp_path):
    source = tmp_path / "Ambiguous.pdf"
    report(source, 0, ambiguous=True)
    with closing(Session(source)) as session:
        words = {w[4]: w[:4] for w in session.render(1, 1)[0]["words"]}
        assert words["RAIL"] == pytest.approx(words["RIAL"], abs=0.002)
        with pytest.raises(ValueError):
            edit(session, "markup", rects=[words["RAIL"]], mark="highlight")
        assert not session.state()["dirty"]
