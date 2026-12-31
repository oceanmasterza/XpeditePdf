from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from apps.edit_links import LinkDialog
from core.edit_link import review
from core.engine import Session
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_page_links import LOCAL, guide, read
from tests.test_text_choice import app as app
from tests.test_text_choice import editor as editor
from tests.test_text_choice import wait
from tests.test_text_fidelity import pixels
from tests.test_workspace import shell as shell


def edit(s, kind="edit_link", **opts):
    s.edit(kind, 0, Event(), lambda *_: None, **opts)


def options(s, row=None, **opts):
    data, _ = review(s, 0, Event())
    args = (
        data["rows"][row].copy()
        if row is not None
        else dict(slot=-1, rect=[12, 15, 70, 39], target=1)
    )
    return dict(token=data["token"], remove=False, **args) | opts


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize(
    "entry", [LOCAL, "/A <</S/GoTo/D [TARGET /XYZ 3 4 1]>>", "/Dest (chapter)"]
)
def test_update(tmp_path, rotation, entry):
    src = guide(
        tmp_path / "map.pdf",
        [entry],
        Rotate=str(rotation),
        CropBox="[10 10 220 160]",
        UserUnit="1.25",
    )
    original = src.read_bytes()
    with closing(Session(src)) as s:
        initial = read(s)["items"]
        target = 1 if initial[0][4] == 2 else 2
        args = options(s, 0, target=target)
        edit(s, **args)
        assert read(s)["items"] == [[*initial[0][:4], target]]
        with pytest.raises(ValueError):
            edit(s, **args)
        edit(s, **options(s, 0, rect=[10, 20, 100, 50]))
    with closing(Session(src)) as s:
        s.recover(s.journal.scan()[0]["id"], Event())
        for step in ("recover", "undo", "redo"):
            if step != "recover":
                edit(s, step)
            out = tmp_path / (step + ".pdf")
            s.save(out, Event())
            with closing(Session(out)) as reopened:
                assert read(reopened)["items"][0] == pytest.approx(
                    [*(initial[0][:4] if step == "undo" else [10, 20, 100, 50]), target], abs=0.002
                )
            reader = PdfReader(out, strict=True)
            mark = reader.pages[0]["/Annots"][0].get_object()
            assert mark["/Dest"][0] == reader.pages[target].indirect_reference
            assert "/A" not in mark
            assert pixels(original, 0).tobytes() == pixels(out.read_bytes(), 0).tobytes()
    assert original == src.read_bytes()


def test_add_remove(tmp_path):
    src = tmp_path / "new.pdf"
    with pdf.open() as doc:
        doc.new_page()
        doc.new_page()
        doc.save(src)
    with closing(Session(src)) as s:
        edit(s, **options(s))
        edit(s, **options(s, rect=[80, 50, 160, 72]))
        edit(s, **options(s, 0, remove=True))
        out = tmp_path / "one.pdf"
        s.save(out, Event())
        with closing(Session(out)) as reopened:
            assert read(reopened)["items"] == [[80, 50, 160, 72, 1]]
        edit(s, **options(s, 0, remove=True))
        assert read(s)["items"] == []


@pytest.mark.parametrize(
    "entry",
    [
        LOCAL + " /F 128",
        LOCAL + " /F 512",
        "/A <</S/URI/URI (https://example.org)>>",
        LOCAL + " /AA <<>>",
    ],
)
def test_protect(tmp_path, entry):
    src = guide(tmp_path / "protected.pdf", [entry])
    with closing(Session(src)) as s:
        data, _ = review(s, 0, Event())
        assert data["rows"] == [] and data["blocked"] == 1
        with pytest.raises(ValueError):
            edit(s, **options(s, slot=0))
        with pytest.raises(ValueError, match="overlap"):
            edit(s, **options(s, rect=[20, 120, 125, 170]))
        assert not s.state()["dirty"]


def test_dialog(tmp_path, app, editor):
    src = guide(tmp_path / "map.pdf", [LOCAL])
    editor.open_file(src)
    wait(lambda: editor.ready)
    menu = editor.build_pages_menu()
    action = next(a for a in menu.actions() if a.text().startswith("Edit page links"))
    action.trigger()
    wait(lambda: isinstance(app.activeModalWidget(), LinkDialog))
    dlg = app.activeModalWidget()
    dlg.set_area([30, 130, 110, 150])
    assert not dlg.go.isEnabled() and "away" in dlg.status.text()
    dlg.links.setCurrentIndex(1)
    assert not dlg.go.isEnabled()
    dlg.destination.setValue(3)
    canvas = dlg.canvas
    frame, scale = canvas.frame()
    start = frame.topLeft().toPoint() + QPoint(20, 20)
    end = start + QPoint(140, 60)
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
    rect = dlg.options()["rect"]
    assert rect[2] - rect[0] == pytest.approx(140 / scale, abs=0.001)
    dlg.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    out = tmp_path / "saved.pdf"
    editor.save(out)
    wait(lambda: not editor.busy and out.exists())
    with closing(Session(out)) as s:
        assert read(s)["items"][0] == pytest.approx([*rect, 2], abs=0.001)


def test_reflow(tmp_path):
    from tests.test_reflow_reference import EXPANDED, proof, selection

    src = tmp_path / "paragraph.pdf"
    with pdf.open(stream=proof()) as doc:
        doc.new_page()
        doc.save(src)
    with closing(Session(src)) as s:
        edit(s, **options(s, rect=[35, 70, 150, 105]))
        with pytest.raises(ValueError, match="link"):
            edit(s, "replace", rects=selection(s), value=" ".join(EXPANDED))
        edit(s, **options(s, 0, rect=[35, 220, 150, 260]))
        edit(s, "replace", rects=selection(s), value=" ".join(EXPANDED))
        out = tmp_path / "flow.pdf"
        s.save(out, Event())
    with closing(Session(out)) as s:
        selection(s, EXPANDED)
        assert read(s)["items"] == [[35, 220, 150, 260, 1]]


def test_reader(tmp_path, shell):
    from tests.test_page_links_ui import click
    from tests.test_workspace import ready

    src = guide(tmp_path / "guide.pdf", [LOCAL])
    out = tmp_path / "new.pdf"
    with closing(Session(src)) as s:
        edit(s, **options(s, 0, target=2, rect=[30, 20, 150, 60]))
        s.save(out, Event())
    (doc,) = shell.open_paths(out)
    ready(doc)
    click(doc, 60, 40)
    wait(lambda: doc.ready and doc.index == 2)
    doc.revisit()
    ready(doc)
    assert doc.index == 0 and not doc.state["dirty"]


def test_move_keeps_name(tmp_path):
    src = guide(tmp_path / "name.pdf", ["/Dest (chapter)"])
    with closing(Session(src)) as s:
        edit(s, **options(s, 0, rect=[40, 40, 140, 80]))
        out = tmp_path / "saved.pdf"
        s.save(out, Event())
    reader = PdfReader(out, strict=True)
    assert reader.pages[0]["/Annots"][0].get_object()["/Dest"] == "chapter"


def test_staged_change_detected(tmp_path):
    from core.edit_link import verify

    src = guide(tmp_path / "map.pdf", [LOCAL])
    with closing(Session(src)) as s, pdf.open(src) as original:
        edit(s, **options(s, 0, target=2))
        with pytest.raises(ValueError, match="destinations"):
            verify(s.doc, original, s.past, Event())


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_whole_paragraph_link(tmp_path, angle):
    from tests.test_reflow_reference import EXPANDED, proof, selection

    src, out = tmp_path / "paragraph.pdf", tmp_path / "flow.pdf"
    with pdf.open(stream=proof(angle=angle)) as doc:
        doc.new_page()
        rect = list(pdf.Rect(38, 65, 250, 149) * doc[0].rotation_matrix)
        doc.save(src)
    with closing(Session(src)) as s:
        edit(s, **options(s, rect=rect))
        boxes = selection(s)
        assert "link to page 2" in s.text_info(0, boxes, Event())["note"]
        before = s.state()
        meta, image = s.text_preview(0, boxes, " ".join(EXPANDED), Event(), alignment="right")
        assert meta["lines"] == 3 and image.width > 0
        assert s.state() == before and selection(s) == boxes
        with pytest.raises(ValueError, match="link"):
            edit(s, "replace", rects=selection(s), value=" ".join(EXPANDED), leading=30)
        edit(s, "replace", rects=selection(s), value=" ".join(EXPANDED), alignment="right")
    with closing(Session(src)) as s:
        (entry,) = s.journal.scan()
        s.recover(entry["id"], Event())
        selection(s, EXPANDED)
        edit(s, "undo")
        selection(s)
        edit(s, "redo")
        s.save(out, Event())
    with closing(Session(out)) as s:
        selection(s, EXPANDED)
        assert read(s)["items"] == [[*rect, 1]]
    with closing(PdfReader(out, strict=True)) as reader:
        (ref,) = reader.pages[0]["/Annots"]
        link = ref.get_object()
        assert list(link["/Rect"]) == [38, 141, 250, 225]
        assert link["/Dest"][0] == reader.pages[1].indirect_reference
    assert pixels(out.read_bytes(), 0) == pixels(proof(EXPANDED, angle=angle, align="right"), 0)


@pytest.mark.parametrize("kind", ["uri", "locked", "duplicate", "missing"])
def test_unsafe_paragraph_link(tmp_path, kind):
    from tests.test_reflow_reference import EXPANDED, proof, selection

    src = tmp_path / "blocked.pdf"
    with pdf.open(stream=proof()) as doc:
        doc.new_page()
        dest = f"/Dest [{doc[1].xref} 0 R /Fit]"
        if kind == "uri":
            dest = "/A <</S/URI/URI (https://example.org)>>"
        elif kind == "locked":
            dest += " /F 128"
        elif kind == "missing":
            dest = ""
        refs = []
        for _ in range(2 if kind == "duplicate" else 1):
            ref = doc.get_new_xref()
            doc.update_object(ref, f"<</Subtype/Link/Rect [38 141 250 225]/Border [0 0 0]{dest}>>")
            refs.append(f"{ref} 0 R")
        doc.xref_set_key(doc[0].xref, "Annots", "[" + " ".join(refs) + "]")
        doc.save(src)
    with closing(Session(src)) as s:
        with pytest.raises(ValueError, match="link"):
            edit(s, "replace", rects=selection(s), value=" ".join(EXPANDED))
        assert not s.state()["dirty"]


@pytest.mark.parametrize("scope", ["paragraph", "word", "phrase", "mixed"])
def test_linked_paragraph_through_worker(tmp_path, app, editor, scope):
    from apps.text_choice import TextChoice
    from tests.test_page_links_ui import click
    from tests.test_reflow_reference import EXPANDED, ORIGINAL, proof, selection

    src, linked, out = (tmp_path / name for name in ("src.pdf", "linked.pdf", "out.pdf"))
    with pdf.open(stream=proof()) as doc:
        doc.new_page()
        if scope == "mixed":
            doc.new_page()
        doc.save(src)
    with closing(Session(src)) as s:
        boxes = selection(s)
        rect = {
            "paragraph": [38, 65, 250, 149],
            "word": boxes[5],
            "phrase": list(pdf.Rect(boxes[4]) | pdf.Rect(boxes[5])),
            "mixed": list(pdf.Rect(boxes[4]) | pdf.Rect(boxes[5])),
        }[scope]
        edit(s, **options(s, rect=rect))
        if scope == "mixed":
            edit(s, **options(s, rect=boxes[0], target=2))
        s.save(linked, Event())
    editor.open_file(linked)
    wait(lambda: editor.ready)
    editor.show_find()
    editor.search.setText(" ".join(ORIGINAL))
    QTest.keyClick(editor.search, Qt.Key.Key_Return)
    wait(lambda: editor.ready and editor.select_result.isEnabled() and not editor.busy)
    editor.select_result.click()
    editor.replace.click()
    wait(lambda: isinstance(app.activeModalWidget(), TextChoice))
    dialog = app.activeModalWidget()
    assert "link to page 2" in dialog.field.accessibleDescription()
    revised = EXPANDED
    if scope in ("phrase", "mixed"):
        revised = ("Record pier positions", "Check pier and file", "the tide report.")
        assert "'the tide'" in dialog.field.accessibleDescription()
        if scope == "mixed":
            assert "link to page 3 follows 'Check'" in dialog.field.accessibleDescription()
    elif scope == "word":
        revised = ("Check tide levels.", "Record the time.")
        assert "'tide'" in dialog.field.accessibleDescription()
    dialog.field.setPlainText(" ".join(revised))
    dialog.preview.click()
    wait(dialog.go.isEnabled)
    assert not editor.state["dirty"]
    dialog.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    editor.save(out)
    wait(lambda: not editor.busy and out.exists())
    points = {
        "phrase": [(58, 134), (96, 134)],
        "mixed": [(58, 134), (96, 134)],
        "word": [(115, 86)],
        "paragraph": [(145, 138)],
    }
    for x, y in points[scope]:
        click(editor, x, y)
        wait(lambda: editor.ready and editor.index == 1)
        editor.revisit()
        wait(lambda: editor.ready and editor.index == 0)
    if scope == "mixed":
        click(editor, 58, 110)
        wait(lambda: editor.ready and editor.index == 2)
        editor.revisit()
        wait(lambda: editor.ready and editor.index == 0)
        click(editor, 58, 86)
        wait(lambda: editor.ready and not editor.busy)
        assert editor.index == 0 and "No supported" in editor.note.text()
    if scope in ("phrase", "mixed"):
        click(editor, 152, 110)
        wait(lambda: editor.ready and not editor.busy)
        assert editor.index == 0 and "No supported" in editor.note.text()
    assert pixels(out.read_bytes(), 0) == pixels(proof(revised), 0)


@pytest.mark.parametrize("phase", ["linked", "wordlink", "phraselink"])
def test_linked_layout_reference(tmp_path, phase):
    from benchmarks.reflow import ORIGINAL, REVISED
    from tests.frozen_layout import MOVED, PHRASE, check, prepare

    source, saved = tmp_path / "Packet.pdf", tmp_path / "Combined.pdf"
    prepare(phase, source)
    revised = {"linked": REVISED, "wordlink": MOVED, "phraselink": PHRASE}[phase]
    with closing(Session(source)) as s:
        words = s.render(0, 1)[0]["words"]
        start = next(i for i, word in enumerate(words) if word[4] == "Check")
        rects = [w[:4] for w in words[start : start + len(" ".join(ORIGINAL).split())]]
        assert "link to page 3" in s.text_info(0, rects, Event())["note"]
        edit(s, "replace", rects=rects, value=" ".join(revised), alignment="center", leading=27)
        if phase == "phraselink":
            selected = [w[:4] for w in s.past[-1]["selection"]]
            info = s.text_info(0, selected, Event())
            assert info["alignment"] == "center" and info["leading"] == 27
            assert "'the tide'" in info["note"]
        s.save(saved, Event())
    check(phase, source, saved)
    with pytest.raises(
        RuntimeError,
        match="Incorrect moved link rectangle"
        if phase != "linked"
        else "Incorrect rewrapped paragraph",
    ):
        check(phase, source, source)


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_word_link_follows_reflow(tmp_path, angle):
    from tests.test_reflow_reference import proof, selection

    src, out = tmp_path / "word.pdf", tmp_path / "moved.pdf"
    with pdf.open(stream=proof(angle=angle)) as doc:
        doc.new_page()
        doc.save(src)
    with closing(Session(src)) as s:
        rect = pdf.Rect(selection(s)[5]) + (-1, -1, 1, 1)
        edit(s, **options(s, rect=list(rect)))
        s.save(out, Event())
    moved = ("Check tide levels.", "Record the time.")
    value = " ".join(moved)
    with closing(Session(out)) as s:
        boxes = selection(s)
        original = read(s)["items"]
        assert "tide" in s.text_info(0, boxes, Event())["note"]
        for bad in ("Record levels.", "Record tide and tide", "Record tide and tide."):
            with pytest.raises(ValueError, match="link"):
                edit(s, "replace", rects=boxes, value=bad)
            assert not s.state()["dirty"]
        s.text_preview(0, boxes, value, Event(), alignment="right")
        assert read(s)["items"] == original
        edit(s, "replace", rects=boxes, value=value, alignment="right")
    with closing(Session(out)) as s:
        (entry,) = s.journal.scan()
        s.recover(entry["id"], Event())
        edit(s, "undo")
        assert read(s)["items"] == original
        edit(s, "redo")
        from core.edit_link import verify

        with pdf.open(out) as original_doc, pytest.raises(ValueError, match="destinations"):
            verify(s.doc, original_doc, s.past, Event())
        result = tmp_path / "saved.pdf"
        s.save(result, Event())
    with closing(Session(result)) as s:
        expected = pdf.Rect(selection(s, moved)[1]) + (-1, -1, 1, 1)
        assert not rect.intersects(expected)
        assert read(s)["items"][0] == pytest.approx([*expected, 1], abs=0.001)
    assert pixels(result.read_bytes(), 0) == pixels(proof(moved, angle=angle, align="right"), 0)


@pytest.mark.parametrize("kind", ["partial", "multiple", "ambiguous", "collision", "multirow"])
def test_word_link_requires_unambiguous_geometry(tmp_path, kind):
    from tests.test_reflow_reference import proof, selection

    src = tmp_path / "partial.pdf"
    with pdf.open(stream=proof()) as doc:
        doc.new_page()
        doc.save(src)
    with closing(Session(src)) as s:
        boxes = selection(s)
        rect = pdf.Rect(boxes[5])
        if kind == "partial":
            rect.x0 += 3
        elif kind == "multiple":
            rect |= pdf.Rect(boxes[6])
        elif kind == "multirow":
            rect |= pdf.Rect(boxes[0])
        elif kind == "ambiguous":
            rect = pdf.Rect(boxes[1])
        else:
            # The final word has spare space after it until it moves before a neighbour.
            rect = pdf.Rect(boxes[6])
            rect.x1 += 15
        edit(s, **options(s, rect=list(rect)))
        before = read(s)["items"]
        with pytest.raises(ValueError, match="link"):
            edit(s, "replace", rects=boxes, value="Check levels. Record the time.")
        assert read(s)["items"] == before


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("flow,zoom", [(False, 100), (True, 173)])
def test_moved_word_hit_boundaries(shell, tmp_path, angle, flow, zoom):
    from benchmarks.reflow import ORIGINAL
    from tests.frozen_layout import MOVED, prepare

    source, saved = tmp_path / "source.pdf", tmp_path / "saved.pdf"
    prepare("wordlink", source)
    with closing(Session(source)) as s:
        words = s.render(0, 1)[0]["words"]
        start = next(i for i, w in enumerate(words) if w[4] == "Check")
        boxes = [w[:4] for w in words[start : start + len(" ".join(ORIGINAL).split())]]
        edit(s, "replace", rects=boxes, value=" ".join(MOVED), alignment="center", leading=27)
        for _ in range(angle // 90):
            edit(s, "rotate", angle=90)
        s.save(saved, Event())
    check_word_boundaries(shell, saved, angle, flow, zoom)


def check_word_boundaries(shell, saved, angle, flow, zoom):
    from math import ceil

    from tests.test_workspace import ready

    before = saved.read_bytes()
    with pdf.open(saved) as document:
        page = document[0]
        assert page.rotation == angle
        matrix = page.transformation_matrix * page.rotation_matrix
        old = pdf.Rect(104, 155, 127, 176) * matrix
        moved = pdf.Rect(86.493, 179, 109.493, 200) * matrix
    (doc,) = shell.open_paths(saved)
    ready(doc)
    if flow:
        doc.toggle_flow()
        ready(doc)
    doc.zoom_to(zoom)
    ready(doc)
    scale = zoom / 100 * 96 / 72
    left, top, right, bottom = [ceil(v * scale) for v in moved]
    x, y = (left + right) // 2, (top + bottom) // 2

    def follow(px, py, target):
        assert doc.index == 0 and doc.canvas.scale == pytest.approx(scale)
        QTest.mouseClick(
            doc.canvas,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.ControlModifier,
            QPoint(px, py),
        )
        ready(doc)
        assert doc.index == target
        if target:
            doc.revisit()
            ready(doc)
        else:
            assert "No supported" in doc.note.text()
        assert doc.index == 0 and not doc.past_views

    follow(round((old.x0 + old.x1) * scale / 2), round((old.y0 + old.y1) * scale / 2), 0)
    for dx, dy, outward_x, outward_y in (
        (left, y, -1, 0),
        (right - 1, y, 1, 0),
        (x, top, 0, -1),
        (x, bottom - 1, 0, 1),
    ):
        follow(dx + outward_x, dy + outward_y, 0)
        follow(dx, dy, 2)
    assert not doc.state["dirty"] and saved.read_bytes() == before


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_linked_phrase_wraps_together(tmp_path, angle):
    from tests.test_reflow_reference import proof, selection

    src, linked, out = (tmp_path / name for name in ("source.pdf", "link.pdf", "saved.pdf"))
    with pdf.open(stream=proof(angle=angle)) as doc:
        doc.new_page()
        doc.save(src)
    with closing(Session(src)) as s:
        boxes = selection(s)
        old = (pdf.Rect(boxes[4]) | pdf.Rect(boxes[5])) + (-1, -1, 1, 1)
        edit(s, **options(s, rect=list(old)))
        s.save(linked, Event())

    # Only "the" fits at the end of line two. Keep the entire link on line three.
    revised = ("Record pier positions", "Check pier and file", "the tide report.")
    value = " ".join(revised)
    with closing(Session(linked)) as s:
        boxes = selection(s)
        assert "'the tide'" in s.text_info(0, boxes, Event())["note"]
        for invalid in ("Check the new tide", "the tide and the tide", "the tide and the tide."):
            with pytest.raises(ValueError, match="link"):
                edit(s, "replace", rects=boxes, value=invalid)
            assert not s.state()["dirty"]
        meta, _ = s.text_preview(0, boxes, value, Event(), alignment="center", leading=26)
        assert meta["lines"] == 3 and not s.state()["dirty"]
        edit(s, "replace", rects=boxes, value=value, alignment="center", leading=26)
    with closing(Session(linked)) as s:
        (entry,) = s.journal.scan()
        s.recover(entry["id"], Event())
        edit(s, "undo")
        assert read(s)["items"][0] == pytest.approx([*old, 1], abs=0.001)
        edit(s, "redo")
        s.save(out, Event())
    with closing(Session(out)) as s:
        boxes = selection(s, revised)
        expected = (pdf.Rect(boxes[-3]) | pdf.Rect(boxes[-2])) + (-1, -1, 1, 1)
        assert not old.intersects(expected)
        assert read(s)["items"][0] == pytest.approx([*expected, 1], abs=0.001)
    assert pixels(out.read_bytes(), 0) == pixels(
        proof(revised, angle=angle, align="center", leading=26), 0
    )


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_two_paragraph_links_exchange_lines(tmp_path, angle):
    from tests.test_reflow_reference import proof, selection

    src, linked, out = (tmp_path / name for name in ("src.pdf", "links.pdf", "out.pdf"))
    with pdf.open(stream=proof(angle=angle)) as doc:
        doc.new_page()
        doc.new_page()
        doc.save(src)
    with closing(Session(src)) as s:
        boxes = selection(s)
        for index, target in ((0, 1), (3, 2)):
            rect = pdf.Rect(boxes[index]) + (-1, -1, 1, 1)
            edit(s, **options(s, rect=list(rect), target=target))
        s.save(linked, Event())
    before = linked.read_bytes()
    revised = ("Record pier positions", "Check pier records.")
    value = " ".join(revised)
    with closing(Session(linked)) as s:
        boxes = selection(s)
        note = s.text_info(0, boxes, Event())["note"]
        assert "'Record'" in note and "'Check'" in note
        initial = read(s)["items"]
        for invalid in ("Record results.", "Check Record and Record"):
            with pytest.raises(ValueError, match="link"):
                edit(s, "replace", rects=boxes, value=invalid)
            assert not s.state()["dirty"] and read(s)["items"] == initial
        s.text_preview(0, boxes, value, Event())
        assert not s.state()["dirty"] and read(s)["items"] == initial
        edit(s, "replace", rects=boxes, value=value)
    with closing(Session(linked)) as s:
        (entry,) = s.journal.scan()
        s.recover(entry["id"], Event())
        edit(s, "undo")
        assert read(s)["items"] == initial
        edit(s, "redo")
        s.save(out, Event())
    with closing(Session(out)) as s:
        boxes = selection(s, revised)
        items = read(s)["items"]
        assert len(items) == 2
        for index, target in ((3, 1), (0, 2)):
            area = pdf.Rect(boxes[index]) + (-1, -1, 1, 1)
            assert items[target - 1] == pytest.approx([*area, target], abs=0.001)
    assert linked.read_bytes() == before
    assert pixels(out.read_bytes(), 0) == pixels(proof(revised, angle=angle), 0)
    reader = PdfReader(out, strict=True)
    annotations = reader.pages[0]["/Annots"]
    assert len(annotations) == 2
    for target, ref in enumerate(annotations, 1):
        dest = ref.get_object()["/Dest"]
        assert dest[0] == reader.pages[target].indirect_reference
        assert dest[1] == "/Fit"


def test_moving_links_cannot_share_padding(tmp_path):
    from tests.test_reflow_reference import proof, selection

    src = tmp_path / "close.pdf"
    with pdf.open(stream=proof()) as doc:
        doc.new_page()
        doc.new_page()
        doc.save(src)
    with closing(Session(src)) as s:
        boxes = selection(s)
        for index, target in ((0, 1), (3, 2)):
            area = pdf.Rect(boxes[index]) + (-5, -1, 5, 1)
            edit(s, **options(s, rect=list(area), target=target))
        before = read(s)["items"]
        # The 8.4 pt gap is wide enough for either margin, but not both.
        value = "First Check Record"
        with pytest.raises(ValueError, match="link"):
            s.text_preview(0, boxes, value, Event())
        with pytest.raises(ValueError, match="link"):
            edit(s, "replace", rects=boxes, value=value)
        assert read(s)["items"] == before
        selection(s)
