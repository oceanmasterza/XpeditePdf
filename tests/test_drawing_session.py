"""PDF Ink across page operations, autosave and Reader to Editor transition."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from apps.draw_mark import Drawing
from apps.review_marks import ReviewMarks
from core.engine import Session
from core.export import execute
from tests.test_drawing_dialog import stroke
from tests.test_mark_review import change, marks, reject
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_review_marks_dialog import confirm
from tests.test_sticky_cases import COMMENT, sheet
from tests.test_text_choice import app as app
from tests.test_text_choice import editor as editor
from tests.test_text_choice import wait


@pytest.mark.parametrize("flow", [False, True])
def test_draw_on_rotated_scan_reader_editor_review(editor, app, tmp_path, flow):
    path = tmp_path / "Scan.pdf"
    copy = tmp_path / "Markup.pdf"
    sheet(path, 270, 2)
    original = path.read_bytes()
    editor.toggle_editor()
    assert not editor.draw_mark.isVisible()
    editor.open_file(path)
    wait(lambda: editor.ready and not editor.busy)
    assert not editor.editor and not editor.canvas.data["words"]
    assert editor.draw_mark.isVisible() and editor.draw_mark.isEnabled()
    if flow:
        editor.scroll_mode.click()
        wait(lambda: editor.ready and editor.flow)
        editor.draw_mark.click()
    else:
        editor.activateWindow()
        QTest.qWait(25)
        QTest.keyClick(
            editor,
            Qt.Key.Key_D,
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier,
        )
    wait(lambda: isinstance(app.activeModalWidget(), Drawing))
    d = app.activeModalWidget()
    assert d.view.page.width() == 224 and d.view.page.height() == 384
    stroke(d)
    d.widths.setCurrentIndex(2)
    d.go.click()
    wait(lambda: editor.ready and not editor.busy and editor.state["revision"] == 1)
    editor.switch.click()
    assert editor.editor and editor.state["dirty"]
    editor.comments.click()
    wait(lambda: isinstance(app.activeModalWidget(), ReviewMarks))
    review = app.activeModalWidget()
    assert review.comment.value() == "" and not review.comment.isReadOnly()
    review.comment.setPlainText(COMMENT)
    review.go.click()
    wait(lambda: editor.ready and editor.state["revision"] == 2)
    editor.comments.click()
    wait(lambda: isinstance(app.activeModalWidget(), ReviewMarks))
    review = app.activeModalWidget()
    assert review.comment.value() == COMMENT
    review.remove.click()
    confirm(review, "Remove mark")
    wait(lambda: editor.ready and editor.state["revision"] == 3)
    for revision, action in enumerate([editor.undo, editor.redo, editor.undo], 4):
        action.click()
        wait(lambda n=revision: editor.ready and editor.state["revision"] == n)
    editor.save(copy)
    wait(lambda: copy.exists() and not editor.busy)
    with closing(PdfReader(copy, strict=True)) as reader:
        (ref,) = reader.pages[0]["/Annots"]
        item = ref.get_object()
        assert item["/Subtype"] == "/Ink" and item["/Contents"] == COMMENT
        assert item["/BS"]["/W"] == 2
        assert item["/InkList"] == [[115, 87, 110, 87, 110, 82, 115, 82, 120, 82]]
    editor.open_file(copy)
    wait(lambda: editor.ready and editor.path == copy)
    editor.comments.click()
    wait(lambda: isinstance(app.activeModalWidget(), ReviewMarks))
    review = app.activeModalWidget()
    assert review.comment.value() == COMMENT and review.comment.isReadOnly()
    review.close_button.click()
    assert path.read_bytes() == original


def test_crop_rotate_duplicate_recover_extract_and_remove(tmp_path):
    path = tmp_path / "Survey.pdf"
    with pdf.open() as document:
        for _ in range(3):
            document.new_page(width=600, height=720)
        document.save(path)
    source = path.read_bytes()
    opts = dict(
        strokes=[[[75, 150], [125, 155], [155, 178]], [[99, 99], [99, 121]]],
        width=2,
        colour="#16775B",
        comment="Revise",
    )
    with closing(Session(path)) as session:
        change(session, "freehand", 0, **opts)
        opts["strokes"][0][1][0] = 300
        (mark,) = marks(session, 0)
        key = mark["identifier"]
        assert key and mark["kind"] == "Ink"
        change(session, "crop_page", 0, margins=[10, 10, 10, 10])
        change(session, "rotate", 0, angle=90)
        change(session, "duplicate", 0)
        for i in (0, 1):
            assert marks(session, i)[0]["identifier"] is None
            reject(session, i, key)
        twin = tmp_path / "Twin.pdf"
        session.save(twin, Event())
        with closing(PdfReader(twin, strict=True)) as result:
            refs = [result.pages[i]["/Annots"][0] for i in (0, 1)]
            assert refs[0] != refs[1]
            for i, ref in enumerate(refs):
                assert ref.get_object().raw_get("/P") == result.pages[i].indirect_reference
        change(session, "delete", 1)
        change(session, "reverse", 0, first=0, last=2)
        change(session, "comment", 2, identifier=key, comment=COMMENT)
    with closing(Session(path)) as session:
        (entry,) = session.journal.scan()
        assert session.recover(entry["id"], Event())["dirty"]
        assert marks(session, 2)[0]["comment"] == COMMENT
        extract = tmp_path / "Sheet.pdf"
        execute(
            "export",
            session,
            Event(),
            lambda *_: None,
            path=str(extract),
            fmt="pdf",
            first=2,
            last=3,
        )
        with closing(PdfReader(extract, strict=True)) as result:
            page = result.pages[0]
            item = page["/Annots"][0].get_object()
            assert item.raw_get("/P") == page.indirect_reference
            assert item["/Contents"] == COMMENT and page.rotation == 90
            assert item["/InkList"] == [[75, 570, 125, 565, 155, 542], [99, 621, 99, 599]]
        change(session, "remove_mark", 2, identifier=key)
        output = tmp_path / "Removed.pdf"
        session.save(output, Event())
        with closing(PdfReader(output, strict=True)) as result:
            assert not result.pages[2].get("/Annots")
    assert path.read_bytes() == source


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("inside", [True, False])
def test_imported_padding_alone_cannot_disclose_off_page_comment(tmp_path, rotation, inside):
    # The full annotation has at least six extra units of padding. A sliver
    # of its /Rect can reach the sheet with no actual ink on the visible page.
    path = tmp_path / "Drawing.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=200, height=250)
        x = 43 if inside else 36
        ink = page.add_ink_annot([[[x, 100], [x, 116]]])
        ink.set_info(content=COMMENT)
        ink.update()
        page.set_cropbox(pdf.Rect(40, 50, 180, 210))
        page.set_rotation(rotation)
        doc.xref_set_key(page.xref, "UserUnit", "2")
        doc.save(path)
    with closing(Session(path)) as session:
        native = session.doc[0]
        item = next(native.annots())
        assert native.rect.intersects(pdf.Rect(pdf.mupdf.pdf_bound_annot(item.this)))
        entries = marks(session, 0)
        if inside:
            assert (
                len(entries) == 1
                and entries[0]["comment"] == COMMENT
                and entries[0]["identifier"] is None
            )
        else:
            assert not entries
