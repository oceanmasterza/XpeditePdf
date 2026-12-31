"""Independent vector placement and paint order checks."""

from contextlib import closing
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pytest
from PIL import ImageChops
from pypdf import PdfReader
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest

from apps.vectors import GuideDialog, VectorDialog, guide_positions
from core.engine import Session
from core.vectors import review
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_text_choice import editor as editor
from tests.test_text_choice import wait
from tests.test_text_fidelity import pixels


def drawing(angle=0, *, changed=None, crop=True, shared=False):
    with pdf.open() as doc:
        page = doc.new_page(width=400, height=330)
        # One paint group sets the fill used by a later shape.
        parts = [b"q 1 0 0 1 10 20 cm 0.2 0.6 0.4 rg 40 80 130 100 re f"]
        if changed != "delete":
            parts.append(b"1 0 0 rg " + (changed or b"80 110 60 40 re") + b" f")
        else:
            parts.append(b"1 0 0 rg")
        parts.append(b"190 110 40 40 re f 0 0 1 rg 115 85 20 100 re f Q")
        parts.append(b"q 2 w 0 0 0 RG 50 240 m 70 260 150 260 170 240 c S Q")
        ref = doc.get_new_xref()
        doc.update_object(ref, "<<>>")
        doc.update_stream(ref, b"\n".join(parts))
        page.set_contents(ref)
        if crop:
            page.set_cropbox(pdf.Rect(20, 30, 370, 310))
        page.set_rotation(angle)
        if shared:
            # Separate page objects sharing the original content.
            doc.new_page(width=400, height=330).set_contents(ref)
        return doc.tobytes()


def change(session, pos=1, **kwargs):
    info, _ = review(session, 0, Event())
    return (
        dict(token=info["token"], position=pos, dx=0, dy=0, scale=100, angle=0, remove=False)
        | kwargs
    )


def edit(session, kind="vector", **kwargs):
    return session.edit(kind, 0, Event(), lambda *_: None, **kwargs)


@pytest.mark.parametrize(
    "angle,offset", [(0, (10, -5)), (90, (5, 10)), (180, (-10, 5)), (270, (-5, -10))]
)
@pytest.mark.parametrize("crop", [False, True])
@pytest.mark.parametrize("action", ["move", "turn", "delete", "corner", "resize"])
def test_transformed_paths(tmp_path, angle, offset, crop, action):
    source = tmp_path / "art.pdf"
    original = drawing(angle, crop=crop)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        options = change(session)
        if action == "move":
            options.update(dx=offset[0], dy=offset[1])
            result = b"90 115 60 40 re"
        elif action == "resize":
            sx, sy = (150, 50) if angle in (0, 180) else (50, 150)
            options.update(scale=sx, scale_y=sy)
            result = b"65 120 90 20 re"
        elif action == "corner":
            options.update(node=2, dx=offset[0], dy=offset[1])
            result = b"80 110 m 140 110 l 150 155 l 80 150 l h"
        elif action == "turn":
            options.update(angle=90, scale=150)
            result = b"80 85 60 90 re"
        else:
            options.update(remove=True)
            result = "delete"
        expected = drawing(angle, crop=crop, changed=result)
        _, preview = review(session, 0, Event(), options)
        assert preview.width and not session.state()["dirty"] and not session.journal.scan()
        assert edit(session, **options)["dirty"]
    with closing(Session(source)) as session:
        (entry,) = session.journal.scan()
        session.recover(entry["id"], Event())
        for step, ref in (("recover", expected), ("undo", original), ("redo", expected)):
            if step != "recover":
                edit(session, step)
            output = tmp_path / f"{step}.pdf"
            session.save(output, Event())
            actual = output.read_bytes()
            assert ImageChops.difference(pixels(ref, 0), pixels(actual, 0)).getbbox() is None
            page = PdfReader(BytesIO(actual), strict=True).pages[0]
            assert page.rotation == angle
            assert not page.images
    assert source.read_bytes() == original


def test_curve_in_shared_stream_and_stale_selection(tmp_path):
    original = drawing(shared=True)
    source = tmp_path / "shared.pdf"
    source.write_bytes(original)
    with closing(Session(source)) as session:
        options = change(session, 4, dx=17, dy=3)
        assert edit(session, **options)["dirty"]
        with pytest.raises(ValueError, match="changed"):
            edit(session, **options)
        assert len(session.past) == 1
        saved = tmp_path / "copy.pdf"
        session.save(saved, Event())
    with pdf.open(saved) as doc:
        assert doc[0].get_contents() != doc[1].get_contents()
        assert b"67 237 m" in doc[0].read_contents()
        assert b"87 257 167 257 187 237 c" in doc[0].read_contents()
    assert (
        ImageChops.difference(pixels(original, 1), pixels(saved.read_bytes(), 1)).getbbox() is None
    )
    assert source.read_bytes() == original


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_editor_pick_preview_save(tmp_path, app, editor, angle):
    source = tmp_path / "objects.pdf"
    source.write_bytes(drawing(angle))
    editor.open_file(source)
    wait(lambda: editor.ready)
    menu = editor.build_pages_menu()
    next(a for a in menu.actions() if a.text().startswith("Edit vector path")).trigger()
    wait(lambda: isinstance(app.activeModalWidget(), VectorDialog))
    dlg = app.activeModalWidget()
    canvas = dlg.canvas

    def click(x, y):
        # Display rotation, after cropping 20 points left and 30 above.
        px, py = {0: (x, y), 90: (280 - y, x), 180: (350 - x, 280 - y), 270: (y, 350 - x)}[angle]
        frame, scale = canvas.frame()
        QTest.mouseClick(
            canvas,
            Qt.MouseButton.LeftButton,
            pos=(frame.topLeft() + QPointF(px, py) * scale).toPoint(),
        )

    click(110, 145)
    assert dlg.path.currentRow() == 3
    click(90, 145)
    assert dlg.path.currentRow() == 1
    frame, scale = canvas.frame()
    start = (
        frame.topLeft()
        + QPointF(*{0: (90, 145), 90: (135, 90), 180: (260, 135), 270: (145, 260)}[angle]) * scale
    ).toPoint()
    end = start + QPointF(17, 11).toPoint()
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(canvas, end)
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
    assert dlg.fields["dx"].value() == pytest.approx(17 / scale, abs=0.01)
    assert dlg.fields["dy"].value() == pytest.approx(11 / scale, abs=0.01)
    dlg.fields["dx"].setValue(1000)
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert "visible page" in dlg.status.text() and not dlg.go.isEnabled()
    dlg.fields["dx"].setValue(10)
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.remove.setChecked(True)
    assert not dlg.go.isEnabled() and canvas.preview is None
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled()
    dlg.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    output = tmp_path / "deleted.pdf"
    editor.save(output)
    wait(lambda: not editor.busy and output.exists())
    expected = drawing(angle, changed="delete")
    assert (
        ImageChops.difference(pixels(expected, 0), pixels(output.read_bytes(), 0)).getbbox() is None
    )


@pytest.mark.parametrize(
    "overrides",
    [
        dict(dx=500),
        dict(node=0, dx=500),
        dict(node=True, dx=5),
        dict(node=-1, dx=5),
        dict(node=4, dx=5),
        dict(node=1, remove=True),
        dict(node=1, angle=15),
        dict(node=1, scale=80),
        dict(node=1, dx=5, pos=[0, 1]),
        dict(scale=0),
        dict(order="bad"),
        dict(order="front", dx=5),
        dict(order="front", grouping="group", pos=[0, 1]),
        dict(order="back", pos=0),
        dict(order="forward", pos=4),
        dict(grouping="group"),
        dict(grouping="group", pos=[0, 1], dx=1),
        dict(grouping="group", pos=[0, 1], remove=True),
        dict(grouping="ungroup", pos=[0, 1]),
        dict(grouping="bad", pos=[0, 1]),
        dict(scale_y=True),
        dict(scale_y=float("nan")),
        dict(scale_y=1001),
        dict(scale_y=0),
        dict(scale_y=100),
        dict(scale_y=150, node=1, dx=5),
        dict(angle=float("nan")),
        dict(remove=1),
        dict(position=99),
        dict(dx=True),
        {},
    ],
)
def test_invalid_edit_keeps_redo(tmp_path, overrides):
    source = tmp_path / "objects.pdf"
    original = drawing()
    source.write_bytes(original)
    with closing(Session(source)) as session:
        edit(session, **change(session, dy=5))
        edit(session, "undo")
        before = session.state()
        options = change(session, **overrides)
        with pytest.raises(ValueError):
            review(session, 0, Event(), options)
        with pytest.raises(ValueError):
            edit(session, **options)
        assert session.state() == before and not session.journal.scan()
        assert edit(session, "redo")["dirty"]
    assert source.read_bytes() == original


def test_cancel_after_stream_replacement(tmp_path, monkeypatch):
    from core import vectors

    source = tmp_path / "objects.pdf"
    original = drawing()
    source.write_bytes(original)
    with closing(Session(source)) as session:
        options = change(session, dx=20)
        before = session.state()
        event = Event()
        copy = vectors.content_copy

        def interrupt(*args):
            result = copy(*args)
            event.set()
            return result

        monkeypatch.setattr(vectors, "content_copy", interrupt)
        with pytest.raises(InterruptedError):
            session.edit("vector", 0, event, lambda *_: None, **options)
        assert session.state() == before and not session.journal.scan()
        assert change(session, dx=20) == options
    assert source.read_bytes() == original


def test_reject_clip_and_hidden_path(tmp_path):
    for prefix, error in [
        (b"q 0 0 400 330 re W n Q ", "Clipping"),
        (b"0 0 0 rg 65 100 10 10 re f ", "visible effect"),
    ]:
        source = tmp_path / f"{error}.pdf"
        with pdf.open(stream=drawing()) as doc:
            page = doc[0]
            doc.update_stream(page.get_contents()[0], prefix + page.read_contents())
            doc.save(source)
        with closing(Session(source)) as session:
            with pytest.raises(ValueError, match=error):
                edit(session, **change(session, 0, remove=True))
            assert not session.state()["dirty"] and not session.journal.scan()


def test_owner_pier_fixture(tmp_path, app, editor):
    from benchmarks.reflow import sheet

    source = tmp_path / "Pier inspection.pdf"
    original = sheet()
    source.write_bytes(original)
    editor.open_file(source)
    wait(lambda: editor.ready)
    editor.edit_vector()
    wait(lambda: not editor.busy)
    dlg = app.activeModalWidget()
    assert isinstance(dlg, VectorDialog)
    canvas = dlg.canvas
    frame, scale = canvas.frame()
    point = (frame.topLeft() + QPointF(485, 200) * scale).toPoint()
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=point)
    row = canvas.data["paths"][dlg.path.currentRow()]
    assert row["box"] == pytest.approx([483, 185, 487, 253])
    dlg.fields["dx"].setValue(8)
    dlg.grab().save(str(tmp_path / "pier.png"))
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    output = tmp_path / "pier-copy.pdf"
    editor.save(output)
    wait(lambda: not editor.busy and output.exists())
    before = PdfReader(BytesIO(original), strict=True).pages[0]
    after = PdfReader(output, strict=True).pages[0]
    assert before.extract_text() == after.extract_text()
    assert not after.images
    diff = ImageChops.difference(pixels(original, 0), pixels(output.read_bytes(), 0))
    assert diff.getbbox() == (966, 370, 990, 506)
    assert source.read_bytes() == original


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_link_at_destination_is_protected(tmp_path, angle):
    source = tmp_path / "links.pdf"
    with pdf.open(stream=drawing()) as doc:
        page = doc[0]
        page.set_rotation(0)
        page.insert_link(
            dict(kind=pdf.LINK_URI, uri="https://example.org/")
            | {"from": pdf.Rect(145, 130, 155, 145)}
        )
        page.set_rotation(angle)
        doc.save(source)
    with closing(Session(source)) as session:
        dx, dy = {0: (30, 0), 90: (0, 30), 180: (-30, 0), 270: (0, -30)}[angle]
        with pytest.raises(ValueError, match="link"):
            edit(session, **change(session, dx=dx, dy=dy))
        with pytest.raises(ValueError, match="link"):
            edit(session, **change(session, node=2, dx=dx, dy=dy))
        assert not session.state()["dirty"] and not session.journal.scan()


def test_rotate_45_degrees_keeps_original_paint_position(tmp_path):
    from math import sqrt

    source = tmp_path / "objects.pdf"
    source.write_bytes(drawing())
    # In native PDF coordinates the positive screen turn is clockwise.
    path = []
    for i, (x, y) in enumerate(((-30, -20), (30, -20), (30, 20), (-30, 20))):
        path.append(
            f"{110 + (x + y) / sqrt(2):.6f} {130 + (y - x) / sqrt(2):.6f} {'l' if i else 'm'}"
        )
    expected = drawing(changed=(" ".join(path) + " h").encode())
    with closing(Session(source)) as session:
        edit(session, **change(session, angle=45))
        saved = tmp_path / "turned.pdf"
        session.save(saved, Event())
    assert (
        ImageChops.difference(pixels(expected, 0), pixels(saved.read_bytes(), 0)).getbbox() is None
    )


def groups(boxes=((30, 50, 40, 40), (80, 50, 20, 40), (220, 150, 35, 25)), angle=0):
    with pdf.open() as doc:
        page = doc.new_page(width=400, height=300)
        refs = []
        for color, box in zip(("1 0 0", "0 0 1", "0 0.6 0"), boxes, strict=True):
            if box is None:
                continue
            x, y, w, h = box
            ref = doc.get_new_xref()
            doc.update_object(ref, "<<>>")
            doc.update_stream(ref, f"q {color} rg {x} {300 - y - h} {w} {h} re f Q\n".encode())
            refs.append(f"{ref} 0 R")
        doc.xref_set_key(page.xref, "Contents", "[" + " ".join(refs) + "]")
        page.set_rotation(angle)
        return doc.tobytes()


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("action", ["rotate", "delete", "scale", "stretch"])
def test_group_across_streams(tmp_path, angle, action):
    original = groups(angle=angle)
    source = tmp_path / "source.pdf"
    source.write_bytes(original)
    with closing(Session(source)) as session:
        options = change(session, [0, 1])
        if action == "rotate":
            options.update(angle=90)
            boxes = ((45, 35, 40, 40), (45, 85, 40, 20))
        elif action == "stretch":
            sx, sy = (160, 50) if angle in (0, 180) else (50, 160)
            options.update(scale=sx, scale_y=sy, angle=90)
            boxes = ((55, 14, 20, 64), (55, 94, 20, 32))
        elif action == "delete":
            options.update(remove=True)
            boxes = (None, None)
        else:
            options.update(scale=200)
            # Expand around (65,70) while keeping both paths on the page.
            dx, dy = {0: (20, 0), 90: (0, 20), 180: (-20, 0), 270: (0, -20)}[angle]
            options.update(dx=dx, dy=dy)
            boxes = ((15, 30, 80, 80), (115, 30, 40, 80))
        edit(session, **options)
        assert len(session.past) == 1
    with closing(Session(source)) as session:
        (entry,) = session.journal.scan()
        session.recover(entry["id"], Event())
        expected = groups((*boxes, (220, 150, 35, 25)), angle)
        for step, ref in (("recover", expected), ("undo", original), ("redo", expected)):
            if step != "recover":
                edit(session, step)
            out = tmp_path / f"{step}.pdf"
            session.save(out, Event())
            assert (
                ImageChops.difference(pixels(ref, 0), pixels(out.read_bytes(), 0)).getbbox() is None
            )
    assert source.read_bytes() == original


@pytest.mark.parametrize("zoom", [0, 1, 3])
def test_snap_drag_and_apply(tmp_path, editor, app, zoom):
    original = groups()
    source = tmp_path / "source.pdf"
    source.write_bytes(original)
    editor.open_file(source)
    wait(lambda: editor.ready)
    editor.edit_vector()
    wait(lambda: isinstance(app.activeModalWidget(), VectorDialog))
    dlg = app.activeModalWidget()
    dlg.zoom.setCurrentIndex(zoom)
    app.processEvents()
    canvas = dlg.canvas
    frame, scale = canvas.frame()

    def point(x, y):
        return (frame.topLeft() + QPointF(x, y) * scale).toPoint()

    QTest.mouseClick(
        canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, point(90, 70)
    )
    assert dlg.indices() == [0, 1]
    start = point(50, 70)
    end = start + QPointF(120 * scale + 3, 60 * scale - 3).toPoint()
    for enabled in (False, True):
        dlg.snap.setChecked(enabled)
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(canvas, end)
        if enabled:
            assert canvas.guides == (220, 150)
        else:
            assert canvas.guides == (None, None)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
        assert dlg.indices() == [0, 1]
        assert (dlg.fields["dx"].value() == 120) == enabled
        assert (dlg.fields["dy"].value() == 60) == enabled
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    out = tmp_path / "moved.pdf"
    editor.save(out)
    wait(lambda: not editor.busy and out.exists())
    expected = groups(((150, 110, 40, 40), (200, 110, 20, 40), (220, 150, 35, 25)))
    assert ImageChops.difference(pixels(expected, 0), pixels(out.read_bytes(), 0)).getbbox() is None
    assert source.read_bytes() == original


@pytest.mark.parametrize("position", [[], [1, 0], [0, 0], [0, True], [0, 3], [-1, 1], "1"])
def test_invalid_group(tmp_path, position):
    source = tmp_path / "original.pdf"
    source.write_bytes(groups())
    with closing(Session(source)) as session:
        with pytest.raises(ValueError):
            edit(session, **change(session, position, remove=True))
        assert not session.state()["dirty"] and not session.journal.scan()


def test_partial_group_failure_and_list_mutation(tmp_path):
    source = tmp_path / "original.pdf"
    source.write_bytes(groups())
    with closing(Session(source)) as session:
        # The first stream fits. The second would cross the right edge.
        with pytest.raises(ValueError, match="visible page"):
            edit(session, **change(session, [0, 2], dx=180))
        assert not session.state()["dirty"] and not session.journal.scan()
        indices = [0, 1]
        edit(session, **change(session, indices, dx=5))
        indices.append(2)
        edit(session, "undo")
        edit(session, "redo")
        info, _ = review(session, 0, Event())
        assert [row["box"][0] for row in info["paths"]] == [35, 85, 220]


def test_drag_again_from_outline_to_page_edge(tmp_path, editor, app):
    source = tmp_path / "original.pdf"
    source.write_bytes(groups())
    editor.open_file(source)
    wait(lambda: editor.ready)
    editor.edit_vector()
    wait(lambda: isinstance(app.activeModalWidget(), VectorDialog))
    dlg = app.activeModalWidget()
    dlg.fields["dx"].setValue(120)
    dlg.snap.setChecked(True)
    canvas = dlg.canvas
    frame, scale = canvas.frame()
    start = (frame.topLeft() + QPointF(170, 70) * scale).toPoint()
    end = (frame.topLeft() + QPointF(379, 149) * scale).toPoint()
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(canvas, end)
    assert canvas.guides == (400, 150)
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
    assert dlg.fields["dx"].value() == 330 and dlg.fields["dy"].value() == 80
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    dest = tmp_path / "edge.pdf"
    editor.save(dest)
    wait(lambda: not editor.busy and dest.exists())
    expected = groups(((360, 130, 40, 40), (80, 50, 20, 40), (220, 150, 35, 25)))
    assert (
        ImageChops.difference(pixels(expected, 0), pixels(dest.read_bytes(), 0)).getbbox() is None
    )


def test_stroke_snap_allows_for_width(tmp_path, app, editor):
    source = tmp_path / "curve.pdf"
    source.write_bytes(drawing())
    editor.open_file(source)
    wait(lambda: editor.ready)
    editor.edit_vector()
    wait(lambda: isinstance(app.activeModalWidget(), VectorDialog))
    dlg = app.activeModalWidget()
    dlg.path.setCurrentRow(4)
    dlg.snap.setChecked(True)
    canvas = dlg.canvas
    # Stroke control points begin at x=30 and the stroke is two points wide.
    offset = canvas.drag(QPointF(-28, 0), 2)
    assert offset.x() == -29 and canvas.guides[0] == 0
    dlg.move_path(offset.x(), offset.y())
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.reject()
    assert not editor.state["dirty"]


def test_multi_select_overlapping_shapes_and_change_mind(tmp_path, app, editor):
    source = tmp_path / "overlap.pdf"
    source.write_bytes(drawing())
    editor.open_file(source)
    wait(lambda: editor.ready)
    editor.edit_vector()
    wait(lambda: isinstance(app.activeModalWidget(), VectorDialog))
    dlg = app.activeModalWidget()
    canvas = dlg.canvas
    frame, scale = canvas.frame()

    def ctrl(x, y):
        QTest.mouseClick(
            canvas,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.ControlModifier,
            (frame.topLeft() + QPointF(x, y) * scale).toPoint(),
        )

    ctrl(90, 145)
    ctrl(110, 145)
    assert dlg.indices() == [0, 1, 3]
    dlg.remove.setChecked(True)
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.preview.click()
    ctrl(110, 145)
    assert dlg.indices() == [0, 1] and not dlg.go.isEnabled() and not dlg.remove.isChecked()
    dlg.path.clearSelection()
    assert not dlg.preview.isEnabled()
    dlg.reject()
    assert not editor.state["dirty"]


def test_node_drag_and_save(tmp_path, editor, app):
    source = tmp_path / "handles.pdf"
    source.write_bytes(drawing(shared=True))
    editor.open_file(source)
    wait(lambda: editor.ready)
    editor.edit_vector()
    wait(lambda: isinstance(app.activeModalWidget(), VectorDialog))
    dlg = app.activeModalWidget()
    dlg.path.setCurrentRow(4)
    dlg.point_mode.click()
    assert not dlg.remove.isEnabled() and not dlg.fields["scale"].isEnabled()
    assert dlg.points.count() == 4
    canvas = dlg.canvas
    app.processEvents()
    frame, scale = canvas.frame()
    start = (frame.topLeft() + QPointF(50, 40) * scale).toPoint()
    end = start + QPointF(15, 20).toPoint()
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(canvas, end)
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
    assert dlg.options()["node"] == 1
    assert dlg.fields["dx"].value() == pytest.approx(15 / scale, abs=0.01)
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.points.setCurrentIndex(2)
    assert not dlg.go.isEnabled() and dlg.options()["dy"] == 0
    dlg.fields["dy"].setValue(20)
    dlg.preview.click()
    wait(lambda: not editor.busy)
    dlg.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    output = tmp_path / "reshaped.pdf"
    editor.save(output)
    wait(lambda: not editor.busy and output.exists())
    with pdf.open(stream=drawing()) as doc:
        ref = doc[0].get_contents()[0]
        doc.update_stream(ref, doc.xref_stream(ref).replace(b"150 260", b"150 240"))
        expected = doc.tobytes()
    for i, data in enumerate([expected, source.read_bytes()]):
        assert (
            ImageChops.difference(pixels(data, i), pixels(output.read_bytes(), i)).getbbox() is None
        )


@pytest.mark.parametrize("bad", ["-1", "1e2", "NaN", "100.01", "1.234", "3,,4", "1," * 64 + "1"])
def test_reject_invalid_custom_guides(bad):
    with pytest.raises(ValueError):
        guide_positions(bad, 100)


@pytest.mark.parametrize("zoom", [0, 3])
def test_custom_guides(tmp_path, editor, app, zoom):
    source = tmp_path / "guides.pdf"
    original = groups()
    source.write_bytes(original)
    editor.open_file(source)
    wait(lambda: editor.ready)
    editor.edit_vector()
    wait(lambda: isinstance(app.activeModalWidget(), VectorDialog))
    dlg = app.activeModalWidget()
    canvas = dlg.canvas
    dlg.zoom.setCurrentIndex(zoom)
    dlg.path.item(1).setSelected(True)

    def settings():
        dlg.custom_button.click()
        wait(lambda: isinstance(app.activeModalWidget(), GuideDialog))
        return app.activeModalWidget()

    guides = settings()
    guides.axes[0].setText("219.25, 0, 219.25")
    guides.axes[1].setText("301")
    guides.accept()
    assert guides.error.text() and canvas.custom == ((), ())
    guides.axes[1].setText("149.5, 300")
    guides.accept()
    assert dlg.snap.isChecked()
    expected = ((0, 219.25), (149.5, 300))
    assert canvas.custom == expected
    guides = settings()
    assert guides.axes[0].text() == "0, 219.25"
    guides.clear()
    guides.reject()
    assert canvas.custom == expected
    app.processEvents()
    frame, scale = canvas.frame()
    start = (frame.topLeft() + QPointF(50, 70) * scale).toPoint()
    end = start + QPointF(120 * scale, 60 * scale).toPoint()
    for enabled in (False, True):
        dlg.snap.setChecked(enabled)
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(canvas, end)
        assert canvas.guides == ((219.25, 149.5) if enabled else (None, None))
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
    assert dlg.options()["dx"] == 119.25 and dlg.options()["dy"] == 59.5
    if not zoom:
        guides = settings()
        guides.clear()
        guides.accept()
        assert canvas.custom == ((), ())
        assert canvas.drag(QPointF(120, 60), scale) == QPointF(120, 60)
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert not dlg.custom_button.isEnabled()
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    out = tmp_path / "result.pdf"
    editor.save(out)
    wait(lambda: not editor.busy and out.exists())
    ref = groups(((149.25, 109.5, 40, 40), (199.25, 109.5, 20, 40), (220, 150, 35, 25)))
    assert ImageChops.difference(pixels(ref, 0), pixels(out.read_bytes(), 0)).getbbox() is None
    assert source.read_bytes() == original


def test_custom_guides_rotated_corner(tmp_path, editor, app):
    source = tmp_path / "turned.pdf"
    source.write_bytes(drawing(90))
    editor.open_file(source)
    wait(lambda: editor.ready)
    editor.edit_vector()
    wait(lambda: isinstance(app.activeModalWidget(), VectorDialog))
    dlg = app.activeModalWidget()
    dlg.path.setCurrentRow(1)
    dlg.point_mode.click()
    dlg.custom_button.click()
    wait(lambda: isinstance(app.activeModalWidget(), GuideDialog))
    settings = app.activeModalWidget()
    settings.axes[0].setText("115")
    settings.axes[1].setText("80")
    QTest.keyClick(settings.axes[1], Qt.Key.Key_Return)
    wait(lambda: app.activeModalWidget() is dlg)
    canvas = dlg.canvas
    app.processEvents()
    frame, scale = canvas.frame()
    start = (frame.topLeft() + QPointF(110, 70) * scale).toPoint()
    end = (frame.topLeft() + QPointF(115, 80) * scale + QPointF(2, -2)).toPoint()
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(canvas, end)
    assert canvas.guides == (115, 80)
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
    assert dlg.options()["node"] == 0 and dlg.options()["dx"] == 5 and dlg.options()["dy"] == 10
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    output = tmp_path / "corner.pdf"
    editor.save(output)
    wait(lambda: not editor.busy and output.exists())
    ref = drawing(90, changed=b"90 115 m 140 110 l 140 150 l 80 150 l h")
    assert ImageChops.difference(pixels(ref, 0), pixels(output.read_bytes(), 0)).getbbox() is None


def test_stretch_stroked_curve(tmp_path):
    source = tmp_path / "curve.pdf"
    source.write_bytes(drawing())
    with closing(Session(source)) as session:
        edit(session, **change(session, 4, scale_y=200))
        output = tmp_path / "taller.pdf"
        session.save(output, Event())
    with pdf.open(stream=drawing()) as ref:
        stream = ref[0].get_contents()[0]
        raw = ref.xref_stream(stream)
        ref.update_stream(
            stream,
            raw.replace(b"50 240 m 70 260 150 260 170 240 c", b"50 230 m 70 270 150 270 170 230 c"),
        )
        expected = ref.tobytes()
    assert (
        ImageChops.difference(pixels(expected, 0), pixels(output.read_bytes(), 0)).getbbox() is None
    )


def test_editor_stretch(tmp_path, app, editor):
    source = tmp_path / "selection.pdf"
    source.write_bytes(groups())
    editor.open_file(source)
    wait(lambda: editor.ready)
    editor.edit_vector()
    wait(lambda: isinstance(app.activeModalWidget(), VectorDialog))
    dlg = app.activeModalWidget()
    dlg.path.item(1).setSelected(True)
    width = dlg.fields["scale"]
    height = dlg.fields["scale_y"]
    height.setValue(125)
    assert width.value() == 125 and "scale_y" not in dlg.options()
    dlg.lock_ratio.click()
    height.setValue(50)
    width.setValue(160)
    dlg.fields["angle"].setValue(90)
    assert dlg.canvas.turn.map(QPointF(30, 50)) == QPointF(75, 14)
    assert dlg.options()["scale_y"] == 50
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.lock_ratio.click()
    assert height.value() == 160 and not dlg.go.isEnabled()
    dlg.lock_ratio.click()
    height.setValue(50)
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    output = tmp_path / "resized.pdf"
    editor.save(output)
    wait(lambda: not editor.busy and output.exists())
    ref = groups(((55, 14, 20, 64), (55, 94, 20, 32), (220, 150, 35, 25)))
    assert ImageChops.difference(pixels(ref, 0), pixels(output.read_bytes(), 0)).getbbox() is None


@pytest.mark.parametrize("same_stream", [False, True])
def test_persistent_group(tmp_path, same_stream):
    source = tmp_path / "input.pdf"
    source.write_bytes(drawing() if same_stream else groups())

    def members(session):
        info, _ = review(session, 0, Event())
        return [p["group"] for p in info["paths"]]

    saved = tmp_path / "grouped.pdf"
    with closing(Session(source)) as session:
        opts = change(session, [0, 1], grouping="group")
        review(session, 0, Event(), opts)
        assert not any(members(session))
        edit(session, **opts)
    with closing(Session(source)) as session:
        (entry,) = session.journal.scan()
        session.recover(entry["id"], Event())
        ids = members(session)
        assert ids[0] and ids[0] == ids[1] and not any(ids[2:])
        edit(session, "undo")
        assert not any(members(session))
        edit(session, "redo")
        assert members(session) == ids
        session.save(saved, Event())
    assert (
        ImageChops.difference(
            pixels(source.read_bytes(), 0), pixels(saved.read_bytes(), 0)
        ).getbbox()
        is None
    )
    with closing(Session(saved)) as session:
        assert members(session) == ids
        with pytest.raises(ValueError, match="every member"):
            edit(session, **change(session, 0, dx=1))
        with pytest.raises(ValueError, match="Ungroup"):
            edit(session, **change(session, [0, 1, 2], grouping="group"))
        edit(session, **change(session, [0, 1], dx=8))
        assert members(session) == ids
        edit(session, **change(session, [0, 1], remove=True))
        assert members(session) == ids[2:]
        edit(session, "undo")
        edit(session, **change(session, [0, 1], grouping="ungroup"))
        assert not any(members(session))
        edit(session, **change(session, 1, dy=3))
        edit(session, "undo")
        edit(session, "undo")
        assert members(session) == ids


def test_editor_persistent_group(tmp_path, editor, app):
    source = tmp_path / "art.pdf"
    source.write_bytes(groups())
    editor.open_file(source)
    wait(lambda: editor.ready)

    def open_dialog():
        editor.edit_vector()
        wait(lambda: isinstance(app.activeModalWidget(), VectorDialog))
        return app.activeModalWidget()

    def apply_dialog(dlg):
        dlg.preview.click()
        wait(lambda: not editor.busy)
        assert dlg.go.isEnabled(), dlg.status.text()
        dlg.go.click()
        wait(lambda: editor.ready and not editor.busy and editor.state["dirty"])

    dlg = open_dialog()
    assert not dlg.grouping.isEnabled()
    dlg.path.item(2).setSelected(True)
    dlg.fields["dx"].setValue(5)
    dlg.grouping.click()
    assert dlg.options()["grouping"] == "group" and dlg.options()["dx"] == 0
    assert not dlg.fields["scale"].isEnabled() and not dlg.remove.isEnabled()
    apply_dialog(dlg)
    dlg = open_dialog()
    assert dlg.path.count() == 2 and dlg.indices() == [0, 2]
    assert not dlg.point_mode.isEnabled() and dlg.grouping.text() == "Ungroup"
    dlg.path.setCurrentRow(1)
    assert dlg.indices() == [1]
    frame, scale = dlg.canvas.frame()
    QTest.mouseClick(
        dlg.canvas,
        Qt.MouseButton.LeftButton,
        pos=(frame.topLeft() + QPointF(230, 160) * scale).toPoint(),
    )
    assert dlg.indices() == [0, 2]
    dlg.fields["dx"].setValue(10)
    apply_dialog(dlg)
    dlg = open_dialog()
    dlg.grouping.click()
    assert dlg.options()["grouping"] == "ungroup"
    apply_dialog(dlg)
    dlg = open_dialog()
    assert dlg.path.count() == 3 and dlg.indices() == [0]
    dlg.reject()
    output = tmp_path / "moved.pdf"
    editor.save(output)
    wait(lambda: not editor.busy and output.exists())
    expected = groups(((40, 50, 40, 40), (80, 50, 20, 40), (230, 150, 35, 25)))
    assert (
        ImageChops.difference(pixels(expected, 0), pixels(output.read_bytes(), 0)).getbbox() is None
    )


def test_group_shared_stream_and_missing_member(tmp_path):
    source = tmp_path / "shared.pdf"
    original = drawing(shared=True)
    source.write_bytes(original)
    saved = tmp_path / "grouped.pdf"
    with closing(Session(source)) as session:
        edit(session, **change(session, [0, 2], grouping="group"))
        session.save(saved, Event())
    for i in (0, 1):
        assert (
            ImageChops.difference(pixels(original, i), pixels(saved.read_bytes(), i)).getbbox()
            is None
        )
    with pdf.open(saved) as doc:
        page = doc[0]
        assert b"%XpediteGroup1" not in doc[1].read_contents()
        (ref,) = page.get_contents()
        raw = doc.xref_stream(ref)
        assert raw.count(b"%XpediteGroup1") == 2
        doc.update_stream(ref, raw.replace(b"%XpediteGroup1", b"%Other", 1))
        doc.save(tmp_path / "external.pdf")
    with closing(Session(tmp_path / "external.pdf")) as session:
        info, _ = review(session, 0, Event())
        assert not any(row["group"] for row in info["paths"])
        edit(session, **change(session, 2, dx=3))


def stacked(angle, order):
    with pdf.open(stream=drawing(angle)) as doc:
        page = doc[0]
        ref = page.get_contents()[0]
        paints = [
            b"0.2 0.6 0.4 rg 50 100 130 100 re f",
            b"1 0 0 rg 90 130 60 40 re f",
            b"1 0 0 rg 200 130 40 40 re f",
            b"0 0 1 rg 125 105 20 100 re f",
            b"2 w 0 0 0 RG 50 240 m 70 260 150 260 170 240 c S",
        ]
        doc.update_stream(ref, b"\n".join(paints[i] for i in order))
        return doc.tobytes()


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize(
    "indices,direction,order",
    [
        ([1], "backward", [1, 0, 2, 3, 4]),
        ([0, 2], "forward", [1, 0, 3, 2, 4]),
        ([1], "front", [0, 2, 3, 4, 1]),
        ([3], "back", [3, 0, 1, 2, 4]),
    ],
)
def test_stacking(tmp_path, angle, indices, direction, order):
    source = tmp_path / "art.pdf"
    original = drawing(angle)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        original_paths = review(session, 0, Event())[0]["paths"]
        op = change(session, indices, order=direction)
        review(session, 0, Event(), op)
        edit(session, **op)
    with closing(Session(source)) as session:
        (entry,) = session.journal.scan()
        session.recover(entry["id"], Event())
        expected = stacked(angle, order)
        for step, ref in (("recover", expected), ("undo", original), ("redo", expected)):
            if step != "recover":
                edit(session, step)
            out = tmp_path / f"{step}.pdf"
            session.save(out, Event())
            assert (
                ImageChops.difference(pixels(ref, 0), pixels(out.read_bytes(), 0)).getbbox() is None
            )
        paths = review(session, 0, Event())[0]["paths"]
        assert paths == [original_paths[i] for i in order]
    assert source.read_bytes() == original


def test_stacking_group_across_streams(tmp_path):
    source = tmp_path / "multi.pdf"
    source.write_bytes(groups(((30, 50, 70, 90), (50, 70, 60, 40), (45, 90, 45, 30))))
    out = tmp_path / "front.pdf"
    with closing(Session(source)) as session:
        edit(session, **change(session, [0, 1], grouping="group"))
        initial = review(session, 0, Event())[0]["paths"]
        edit(session, **change(session, [0, 1], order="front"))
        session.save(out, Event())
    with closing(Session(out)) as session:
        assert review(session, 0, Event())[0]["paths"] == [initial[i] for i in (2, 0, 1)]
        edit(session, **change(session, [1, 2], order="back"))
        assert review(session, 0, Event())[0]["paths"] == initial
    with pdf.open(source) as doc:
        page = doc[0]
        a, b, c = page.get_contents()
        doc.xref_set_key(page.xref, "Contents", f"[{c} 0 R {a} 0 R {b} 0 R]")
        expected = doc.tobytes()
    assert ImageChops.difference(pixels(expected, 0), pixels(out.read_bytes(), 0)).getbbox() is None


@pytest.mark.parametrize("barrier", [b"BT ET", b"[3 1] 0 d", b"link"])
def test_stacking_barriers(tmp_path, barrier):
    source = tmp_path / "blocked.pdf"
    with pdf.open(stream=groups()) as doc:
        page = doc[0]
        if barrier == b"link":
            page.insert_link(
                {
                    "kind": pdf.LINK_URI,
                    "uri": "https://example.org/",
                    "from": pdf.Rect(32, 55, 50, 70),
                }
            )
        else:
            ref = page.get_contents()[0]
            doc.update_stream(ref, doc.xref_stream(ref) + barrier + b"\n")
        doc.save(source)
    with closing(Session(source)) as session:
        op = change(session, 0, order="front")
        with pytest.raises(ValueError, match="text|stroke|link"):
            edit(session, **op)
        assert not session.state()["dirty"] and not session.journal.scan()


def test_stacking_editor(tmp_path, app, editor):
    source = tmp_path / "art.pdf"
    source.write_bytes(drawing())
    editor.open_file(source)
    wait(lambda: editor.ready)
    editor.edit_vector()
    wait(lambda: isinstance(app.activeModalWidget(), VectorDialog))
    dlg = app.activeModalWidget()
    dlg.path.setCurrentRow(1)
    dlg.order.setCurrentIndex(dlg.order.findData("front"))
    assert not dlg.fields["dx"].isEnabled() and not dlg.remove.isEnabled()
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.order.setCurrentIndex(0)
    assert not dlg.go.isEnabled() and dlg.fields["dx"].isEnabled()
    dlg.order.setCurrentIndex(dlg.order.findData("front"))
    dlg.preview.click()
    wait(lambda: not editor.busy)
    dlg.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    output = tmp_path / "stack.pdf"
    editor.save(output)
    wait(lambda: not editor.busy and output.exists())
    assert (
        ImageChops.difference(
            pixels(stacked(0, [0, 2, 3, 4, 1]), 0), pixels(output.read_bytes(), 0)
        ).getbbox()
        is None
    )
