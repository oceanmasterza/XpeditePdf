"""Independently typeset row edits and verify both text and rendered output."""

from contextlib import closing
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas

from apps.table_row import TableRowDialog
from core.engine import Session
from core.table_row import review
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_table_cells import ROWS, invoice
from tests.test_text_choice import app as app
from tests.test_text_choice import editor as editor
from tests.test_text_choice import wait
from tests.test_text_fidelity import pixels

NEW = ["0147", "West pier bolts", "39.75"]


def fixture(row, rotation):
    stream = BytesIO()
    c = Canvas(stream, pagesize=(480, 300), invariant=True)
    for x in (30, 160, 300, 450):
        c.line(x, 60, x, 240)
    for y in (60, 120, 180, 240):
        c.line(30, y, 450, y)
    c.setFont("Helvetica", 12)
    for y, values in zip(
        (205, 145, 85), [["Code", "Site", "Price"], row, ["A2", "Harbour", "22.50"]], strict=True
    ):
        for value, x, draw in zip(
            values,
            (38, 230, 442),
            (c.drawString, c.drawCentredString, c.drawRightString),
            strict=True,
        ):
            lines = value.split("\n")
            for i, line in enumerate(lines):
                draw(x, y + 7.8 * (len(lines) - 1 - 2 * i), line)
    c.save()
    with pdf.open(stream=stream.getvalue()) as doc:
        doc[0].set_rotation(rotation)
        return doc.tobytes()


def args(s, changes):
    data, _ = review(s, 0, Event())
    return dict(token=data["token"], table=0, row=1, changes=changes)


def edit(s, kind="table_row", **opts):
    return s.edit(kind, 0, Event(), lambda *_: None, **opts)


def compare(out, expected):
    assert pixels(out.read_bytes(), 0).tobytes() == pixels(expected, 0).tobytes()
    assert (
        PdfReader(out, strict=True).pages[0].extract_text().split()
        == PdfReader(BytesIO(expected), strict=True).pages[0].extract_text().split()
    )


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_align(tmp_path, angle):
    src = tmp_path / "source.pdf"
    original = fixture(["C1", "East", "1,100.00"], angle)
    src.write_bytes(original)
    expected = fixture(NEW, angle)
    with closing(Session(src)) as s:
        opts = args(s, [[i, v] for i, v in enumerate(NEW)])
        _, preview = review(s, 0, Event(), opts)
        assert preview.width and not s.journal.scan()
        edit(s, **opts)
        with pytest.raises(ValueError):
            edit(s, **opts)
    with closing(Session(src)) as s:
        s.recover(s.journal.scan()[0]["id"], Event())
        for step in ("recover", "undo", "redo"):
            if step != "recover":
                edit(s, step)
            out = tmp_path / (step + ".pdf")
            s.save(out, Event())
            compare(out, original if step == "undo" else expected)
    assert src.read_bytes() == original


@pytest.mark.parametrize(
    "changes",
    [
        [[0, "Ok"], [1, "W" * 90]],
        [[0, ""]],
        [[0, "space "]],
        [[1, "A"], [1, "B"]],
        [[3, "extra"]],
        [[0, "too\nmany\nlines"]],
        [[True, "bad"]],
        [[0, "00123"]],
        [],
    ],
)
def test_refusal(tmp_path, changes):
    src = tmp_path / "source.pdf"
    src.write_bytes(invoice())
    with closing(Session(src)) as s:
        with pytest.raises(ValueError):
            edit(s, **args(s, changes))
        assert not s.journal.scan() and not s.state()["dirty"]


def test_dialog(tmp_path, app, editor):
    src = tmp_path / "invoice.pdf"
    src.write_bytes(invoice())
    editor.open_file(src)
    wait(lambda: editor.ready)
    menu = editor.build_pages_menu()
    next(a for a in menu.actions() if a.text().startswith("Edit table row")).trigger()
    wait(lambda: isinstance(app.activeModalWidget(), TableRowDialog))
    dlg = app.activeModalWidget()
    dlg.row.setCurrentIndex(1)
    assert not dlg.preview.isEnabled()
    dlg.cells.item(0, 1).setText("099")
    assert not dlg.row.isEnabled()
    dlg.restore.click()
    assert dlg.row.isEnabled()
    dlg.cells.item(1, 1).setText(NEW[1])
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.cells.item(2, 1).setText(NEW[2])
    assert not dlg.go.isEnabled()
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    out = tmp_path / "edited.pdf"
    editor.save(out)
    wait(lambda: not editor.busy and out.exists())
    rows = [r.copy() for r in ROWS]
    rows[1][1:] = NEW[1:]
    compare(out, invoice(rows=rows))


def test_link_and_repeated_edit(tmp_path):
    from core.edit_link import review as links
    from core.page_links import read
    from core.table_row import verify

    src = tmp_path / "invoice.pdf"
    with pdf.open(stream=invoice()) as doc:
        doc.new_page()
        doc.save(src)
    with closing(Session(src)) as s:
        meta, _ = links(s, 0, Event())
        edit(
            s,
            "edit_link",
            token=meta["token"],
            slot=-1,
            rect=[40, 122, 110, 150],
            target=1,
            remove=False,
        )
        with pytest.raises(ValueError, match="link"):
            edit(s, **args(s, [[0, "007"]]))
        edit(s, **args(s, [[1, "First revision"]]))
        edit(s, **args(s, [[1, "Second revision"]]))
        with pdf.open(src) as wrong, pytest.raises(ValueError, match="character positions"):
            verify(s.doc, wrong, s.past, Event())
        out = tmp_path / "saved.pdf"
        s.save(out, Event())
    with closing(Session(out)) as s:
        assert read(s, 0, Event())["items"] == [[40, 122, 110, 150, 1]]
        assert review(s, 0, Event())[0]["tables"][0][1][1] == "Second revision"
        edit(s, **args(s, [[1, "Third revision"]]))
        again = tmp_path / "again.pdf"
        s.save(again, Event())
        rows = [r.copy() for r in ROWS]
        rows[1][1] = "Third revision"
        compare(again, invoice(rows=rows))


@pytest.mark.parametrize("case", ["hidden", "covered", "tick", "picture", "cross"])
def test_ambiguous(tmp_path, case):
    src = tmp_path / "ambiguous.pdf"
    src.write_bytes(invoice(case))
    with closing(Session(src)) as s:
        with pytest.raises(ValueError):
            review(s, 0, Event())
        assert not s.state()["dirty"]


def multiline(value, angle=0, code="00123"):
    rows = [r.copy() for r in ROWS]
    rows[1][:2] = [code, value]
    with pdf.open(stream=invoice(rows=rows)) as doc:
        doc[0].set_rotation(angle)
        return doc.tobytes()


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize(
    "value", ["Project, west\nNo. 049", "Bay repair\nNo. 011", "Pontoon crew\nField report 17"]
)
def test_multiline(tmp_path, angle, value):
    src = tmp_path / "original.pdf"
    original = multiline("Project, west\nNo. 011", angle)
    src.write_bytes(original)
    expected = multiline(value, angle, "021")
    with closing(Session(src)) as s:
        opts = args(s, [[0, "021"], [1, value]])
        _, image = review(s, 0, Event(), opts)
        assert image.width and not s.journal.scan()
        edit(s, **opts)
    with closing(Session(src)) as s:
        s.recover(s.journal.scan()[0]["id"], Event())
        for step in ("recover", "undo", "redo"):
            if step != "recover":
                edit(s, step)
            out = tmp_path / (step + ".pdf")
            s.save(out, Event())
            compare(out, original if step == "undo" else expected)
    with closing(Session(out)) as s:
        edit(s, **args(s, [[1, "Revised entry\nPier 3"]]))
        again = tmp_path / "again.pdf"
        s.save(again, Event())
        compare(again, multiline("Revised entry\nPier 3", angle, "021"))
    assert src.read_bytes() == original


@pytest.mark.parametrize("value", ["A\nB\nC", "A\n", "A\n B", "A\n" + "W" * 70, "A\n\tB"])
def test_multiline_refuse(tmp_path, value):
    src = tmp_path / "original.pdf"
    src.write_bytes(multiline("Project, west\nNo. 011"))
    with closing(Session(src)) as s:
        with pytest.raises(ValueError):
            edit(s, **args(s, [[0, "021"], [1, value]]))
        assert not s.journal.scan() and not s.state()["dirty"]


def test_multiline_dialog(tmp_path, app, editor):
    src = tmp_path / "original.pdf"
    src.write_bytes(multiline("Project, west\nNo. 011"))
    editor.open_file(src)
    wait(lambda: editor.ready)
    menu = editor.build_pages_menu()
    next(a for a in menu.actions() if a.text().startswith("Edit table row")).trigger()
    wait(lambda: isinstance(app.activeModalWidget(), TableRowDialog))
    dlg = app.activeModalWidget()
    dlg.row.setCurrentIndex(1)
    assert [dlg.cells.verticalHeaderItem(i).text() for i in range(4)] == ["1", "2.1", "2.2", "3"]
    dlg.cells.item(2, 1).setText("Area 42")
    assert dlg.options()["changes"] == [[1, "Project, west\nArea 42"]]
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    out = tmp_path / "changed.pdf"
    editor.save(out)
    wait(lambda: not editor.busy and out.exists())
    compare(out, multiline("Project, west\nArea 42"))


@pytest.mark.parametrize("blank", [(0,), (1,), (2,), (0, 1), (1, 2), (0, 2)])
@pytest.mark.parametrize("angle", [0, 90])
def test_empty(tmp_path, blank, angle):
    def sheet(row):
        rows = [r.copy() for r in ROWS]
        rows[1] = row
        with pdf.open(stream=invoice(rows=rows)) as doc:
            doc[0].set_rotation(angle)
            return doc.tobytes()

    src = tmp_path / "empty.pdf"
    src.write_bytes(sheet(["" if i in blank else v for i, v in enumerate(ROWS[1])]))
    with closing(Session(src)) as s:
        edit(s, **args(s, [[i, v] for i, v in enumerate(NEW)]))
        out = tmp_path / "filled.pdf"
        s.save(out, Event())
        compare(out, sheet(NEW))
    with closing(Session(out)) as s:
        edit(s, **args(s, [[blank[0], "Test"]]))
        out = tmp_path / "second.pdf"
        s.save(out, Event())
        expected = NEW.copy()
        expected[blank[0]] = "Test"
        compare(out, sheet(expected))


def test_fill_after_neighbor_edit(tmp_path):
    src = tmp_path / "source.pdf"
    src.write_bytes(invoice())
    with closing(Session(src)) as s:
        first = args(s, [[1, "New date"]])
        first["row"] = 3
        edit(s, **first)
        second = args(s, [[2, "9.99"]])
        second["row"] = 3
        edit(s, **second)
    with closing(Session(src)) as s:
        s.recover(s.journal.scan()[0]["id"], Event())
        out = tmp_path / "filled.pdf"
        s.save(out, Event())
        rows = [r.copy() for r in ROWS]
        rows[3][1:] = ["New date", "9.99"]
        compare(out, invoice(rows=rows))


def test_empty_dialog(tmp_path, app, editor):
    src = tmp_path / "source.pdf"
    src.write_bytes(invoice())
    editor.open_file(src)
    wait(lambda: editor.ready)
    menu = editor.build_pages_menu()
    next(a for a in menu.actions() if a.text().startswith("Edit table row")).trigger()
    wait(lambda: isinstance(app.activeModalWidget(), TableRowDialog))
    dlg = app.activeModalWidget()
    dlg.row.setCurrentIndex(3)
    from PySide6.QtCore import Qt

    assert dlg.cells.item(2, 1).flags() & Qt.ItemFlag.ItemIsEditable
    dlg.cells.item(2, 1).setText("15.95")
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    out = tmp_path / "filled.pdf"
    editor.save(out)
    wait(lambda: not editor.busy and out.exists())
    rows = [r.copy() for r in ROWS]
    rows[3][2] = "15.95"
    compare(out, invoice(rows=rows))


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_change_line_count(tmp_path, angle):
    source = tmp_path / "original.pdf"
    original = multiline("Project", angle)
    source.write_bytes(original)
    with closing(Session(source)) as s:
        edit(s, **args(s, [[1, "North pier\nWest"]]))
    with closing(Session(source)) as s:
        (entry,) = s.journal.scan()
        s.recover(entry["id"], Event())
        edit(s, "undo")
        edit(s, "redo")
        out = tmp_path / "two.pdf"
        s.save(out, Event())
    rows = [row.copy() for row in ROWS]
    rows[1][1] = "North pier\nWest"
    with pdf.open(stream=invoice(rows=rows, middle_offset=14.5)) as doc:
        doc[0].set_rotation(angle)
        compare(out, doc.tobytes())
    with closing(Session(out)) as s:
        edit(s, **args(s, [[1, "South"]]))
        saved = tmp_path / "one.pdf"
        s.save(saved, Event())
    compare(saved, multiline("South", angle))
    assert source.read_bytes() == original


def test_line_controls(tmp_path, app, editor):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLineEdit

    src = tmp_path / "original.pdf"
    src.write_bytes(multiline("North pier"))
    editor.open_file(src)
    wait(lambda: editor.ready)
    menu = editor.build_pages_menu()
    next(a for a in menu.actions() if a.text().startswith("Edit table row")).trigger()
    wait(lambda: isinstance(app.activeModalWidget(), TableRowDialog))
    dlg = app.activeModalWidget()
    dlg.row.setCurrentIndex(1)
    dlg.cells.setCurrentCell(1, 1)
    assert not dlg.remove_line.isEnabled()
    dlg.add_line.click()
    wait(lambda: isinstance(app.focusWidget(), QLineEdit))
    field = app.focusWidget()
    QTest.keyClicks(field, "West")
    QTest.keyClick(field, Qt.Key.Key_Return)
    wait(lambda: dlg.options()["changes"] == [[1, "North pier\nWest"]])
    assert dlg.cells.verticalHeaderItem(3).text() == "3"
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.cells.setCurrentCell(2, 1)
    dlg.remove_line.click()
    assert dlg.options()["changes"] == [] and not dlg.go.isEnabled()
    assert dlg.cells.rowCount() == 3
    dlg.restore.click()
    dlg.row.setCurrentIndex(3)
    dlg.cells.setCurrentCell(2, 1)
    assert dlg.add_line.isEnabled()
    dlg.reject()


def test_resize_all_alignments_repeatedly(tmp_path):
    src = tmp_path / "grid.pdf"
    src.write_bytes(fixture(NEW, 0))
    with closing(Session(src)) as s:
        for i, values in enumerate(
            (
                ["A1\nB2", "West\nPier", "11.50\n28.25"],
                ["A1\nB2\nC3", "Site\nWest\nPier", "11.50\n28.25\n7.00"],
                ["A", "Pier", "9.90"],
                ["A\nB", "Pier\nWest", "1.00\n2.00"],
            )
        ):
            edit(s, **args(s, [[j, v] for j, v in enumerate(values)]))
            out = tmp_path / f"step-{i}.pdf"
            s.save(out, Event())
            compare(out, fixture(values, 0))


def test_resize_refuses_tracking_without_changing_other_cells(tmp_path):
    src = tmp_path / "spaced.pdf"
    original = invoice(spacing=0.25)
    src.write_bytes(original)
    with closing(Session(src)) as s:
        options = args(s, [[0, "001"], [1, "North\nPier"]])
        with pytest.raises(ValueError, match="spacing"):
            review(s, 0, Event(), options)
        with pytest.raises(ValueError, match="spacing"):
            edit(s, **options)
        assert not s.journal.scan() and not s.state()["dirty"]
    assert src.read_bytes() == original


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_blank_multiline(tmp_path, angle):
    src = tmp_path / "blank.pdf"
    original = multiline("", angle)
    src.write_bytes(original)
    with closing(Session(src)) as s:
        changes = args(s, [[0, "123"], [1, "Pier 2\nNorth"], [2, "25.00"]])
        review(s, 0, Event(), changes)
        assert not s.state()["dirty"]
        edit(s, **changes)
    with closing(Session(src)) as s:
        (entry,) = s.journal.scan()
        s.recover(entry["id"], Event())
        edit(s, "undo")
        edit(s, "redo")
        saved = tmp_path / "filled.pdf"
        s.save(saved, Event())
    rows = [r.copy() for r in ROWS]
    rows[1] = ["123", "Pier 2\nNorth", "25.00"]
    with pdf.open(stream=invoice(rows=rows, middle_offset=14.5)) as doc:
        doc[0].set_rotation(angle)
        compare(saved, doc.tobytes())
    with closing(Session(saved)) as s:
        edit(s, **args(s, [[1, "North"]]))
        out = tmp_path / "again.pdf"
        s.save(out, Event())
    rows[1][1] = "North"
    with pdf.open(stream=invoice(rows=rows)) as doc:
        doc[0].set_rotation(angle)
        compare(out, doc.tobytes())
    assert src.read_bytes() == original


def blank_grid(alignment, filled=False):
    stream = BytesIO()
    c = Canvas(stream, pagesize=(480, 300), invariant=True)
    for x in (30, 170, 310, 450):
        c.line(x, 60, x, 240)
    for y in (60, 120, 180, 240):
        c.line(30, y, 450, y)
    c.setFont("Helvetica-Bold", 12)
    c.setFillColorRGB(0.125, 0.375, 0.625)
    draw = c.drawCentredString if alignment == "center" else c.drawRightString
    xs = [100, 240, 380] if alignment == "center" else [162, 302, 442]
    for j, x in enumerate(xs):
        draw(x, 205, f"Heading {j}")
    for j, x in enumerate(xs):
        if j == 0:
            draw(x, 145, "Label")
        elif filled:
            draw(x, 152.8, "Pier" if j == 1 else "15.95")
            draw(x, 137.2, "West" if j == 1 else "12.00")
    for j, x in enumerate(xs):
        draw(x, 85, f"Footer {j}")
    c.save()
    return stream.getvalue()


@pytest.mark.parametrize("alignment", ["center", "right"])
def test_adjacent_blank_multiline(tmp_path, alignment):
    src = tmp_path / "source.pdf"
    src.write_bytes(blank_grid(alignment))
    with closing(Session(src)) as s:
        edit(s, **args(s, [[1, "Pier\nWest"], [2, "15.95\n12.00"]]))
        out = tmp_path / "filled.pdf"
        s.save(out, Event())
    compare(out, blank_grid(alignment, True))


@pytest.mark.parametrize("value", ["North\nSouth\nWest", "North\n" + "W" * 60])
def test_blank_overflow_preserves_row(tmp_path, value):
    src = tmp_path / "blank.pdf"
    original = multiline("")
    src.write_bytes(original)
    with closing(Session(src)) as s:
        options = args(s, [[0, "012"], [1, value]])
        with pytest.raises(ValueError, match="cell edge"):
            review(s, 0, Event(), options)
        with pytest.raises(ValueError, match="cell edge"):
            edit(s, **options)
        assert not s.state()["dirty"] and not s.journal.scan()
    assert src.read_bytes() == original


def test_add_lines_to_blank_cells_dialog(tmp_path, app, editor):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLineEdit

    src = tmp_path / "original.pdf"
    src.write_bytes(blank_grid("right"))
    editor.open_file(src)
    wait(lambda: editor.ready)
    menu = editor.build_pages_menu()
    next(a for a in menu.actions() if a.text().startswith("Edit table row")).trigger()
    wait(lambda: isinstance(app.activeModalWidget(), TableRowDialog))
    dlg = app.activeModalWidget()
    dlg.row.setCurrentIndex(1)
    for pos, top, bottom in ((1, "Pier", "West"), (3, "15.95", "12.00")):
        dlg.cells.setCurrentCell(pos, 1)
        dlg.cells.currentItem().setText(top)
        dlg.add_line.click()
        wait(lambda: isinstance(app.focusWidget(), QLineEdit))
        field = app.focusWidget()
        QTest.keyClicks(field, bottom)
        QTest.keyClick(field, Qt.Key.Key_Return)
        wait(lambda: dlg.cells.item(pos + 1, 1).text() == bottom)
    assert dlg.options()["changes"] == [[1, "Pier\nWest"], [2, "15.95\n12.00"]]
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    out = tmp_path / "filled.pdf"
    editor.save(out)
    wait(lambda: not editor.busy and out.exists())
    compare(out, blank_grid("right", True))


def test_blank_insert_budget_is_shared(tmp_path, monkeypatch):
    src = tmp_path / "grid.pdf"
    original = blank_grid("center")
    src.write_bytes(original)
    with closing(Session(src)) as s:
        monkeypatch.setattr("core.table_row.MAX_CONTENT", 180)
        review(s, 0, Event(), args(s, [[1, "Pier\nWest"]]))
        with pytest.raises(ValueError, match="too large"):
            edit(s, **args(s, [[1, "Pier\nWest"], [2, "15.95\n12.00"]]))
        assert not s.state()["dirty"] and not s.journal.scan()
    assert src.read_bytes() == original


def styled_grid(row, alignment, angle=0, defect=None, step=16, *, first=False):
    stream = BytesIO()
    c = Canvas(stream, pagesize=(480, 300), invariant=True)
    for x in (30, 170, 310, 450):
        c.line(x, 60, x, 240)
    for y in (60, 120, 180, 240):
        c.line(30, y, 450, y)
    draw, x = {
        "left": (c.drawString, 38),
        "center": (c.drawCentredString, 100),
        "right": (c.drawRightString, 162),
    }[alignment]
    headings = ["Item", "Site", "Total"]
    values_by_row = (row, headings, NEW) if first else (headings, row, NEW)
    for y, values in zip((205, 145, 85), values_by_row, strict=True):
        for j, value in enumerate(values):
            if not value:
                continue
            lines = value.split("\n")
            for i, line in enumerate(lines):
                c.setFont("Helvetica-Bold", 10)
                c.setFillColorRGB(0.125, 0.375, 0.625 if not i or defect != "color" else 0.25)
                dx = 5 if i and defect == "indent" else 0
                dy = 3 if i == 2 and defect == "leading" else 0
                draw(x + 140 * j + dx, y + step / 2 * (len(lines) - 1 - 2 * i) + dy, line)
    c.save()
    with pdf.open(stream=stream.getvalue()) as doc:
        doc[0].set_rotation(angle)
        return doc.tobytes()


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("alignment", ["left", "center", "right"])
def test_multiline_neighbor(tmp_path, alignment, angle):
    src = tmp_path / "source.pdf"
    row = ["", "West pier\nBerth 2", ""]
    original = styled_grid(row, alignment, angle)
    src.write_bytes(original)
    with closing(Session(src)) as s:
        options = args(s, [[0, "A1"], [2, "One\nSecond line\nThree"]])
        review(s, 0, Event(), options)
        edit(s, **options)
    with closing(Session(src)) as s:
        (entry,) = s.journal.scan()
        s.recover(entry["id"], Event())
        edit(s, "undo")
        edit(s, "redo")
        out = tmp_path / "filled.pdf"
        s.save(out, Event())
    compare(out, styled_grid(["A1", row[1], "One\nSecond line\nThree"], alignment, angle))
    assert src.read_bytes() == original


@pytest.mark.parametrize("defect", ["color", "indent", "leading"])
def test_inconsistent_multiline_neighbor(tmp_path, defect):
    src = tmp_path / "mixed.pdf"
    original = styled_grid(["Code", "West\nSouth pier\nNorth", ""], "left", defect=defect)
    src.write_bytes(original)
    with closing(Session(src)) as s:
        options = args(s, [[0, "New"], [2, "15.00"]])
        with pytest.raises(ValueError, match="color|aligned|evenly"):
            edit(s, **options)
        assert not s.state()["dirty"] and not s.journal.scan()
    assert src.read_bytes() == original


@pytest.mark.parametrize("alignment", ["center", "right"])
def test_reuse_inserted_neighbor_after_save(tmp_path, alignment):
    src = tmp_path / "source.pdf"
    src.write_bytes(blank_grid(alignment))
    first = tmp_path / "first.pdf"
    with closing(Session(src)) as s:
        edit(s, **args(s, [[1, "Pier\nWest"]]))
        s.save(first, Event())
    with closing(Session(first)) as s:
        edit(s, **args(s, [[2, "15.95\n12.00"]]))
        out = tmp_path / "second.pdf"
        s.save(out, Event())
    compare(out, blank_grid(alignment, True))


@pytest.mark.parametrize("alignment", ["left", "center", "right"])
def test_reuse_expanded_neighbor(tmp_path, alignment):
    src = tmp_path / "source.pdf"
    src.write_bytes(styled_grid(["", "Station", ""], alignment))
    first = tmp_path / "first.pdf"
    with closing(Session(src)) as s:
        edit(s, **args(s, [[1, "West pier\nBay"]]))
        s.save(first, Event())
    with closing(Session(first)) as s:
        edit(s, **args(s, [[0, "A\nB"], [2, "15.95\n12.00"]]))
        out = tmp_path / "second.pdf"
        s.save(out, Event())
    compare(out, styled_grid(["A\nB", "West pier\nBay", "15.95\n12.00"], alignment, step=13))


def test_multiline_neighbor_dialog(tmp_path, app, editor):
    source = tmp_path / "notes.pdf"
    source.write_bytes(styled_grid(["", "North\nPier", ""], "center"))
    editor.open_file(source)
    wait(lambda: editor.ready)
    menu = editor.build_pages_menu()
    next(a for a in menu.actions() if a.text().startswith("Edit table row")).trigger()
    wait(lambda: isinstance(app.activeModalWidget(), TableRowDialog))
    dlg = app.activeModalWidget()
    dlg.row.setCurrentIndex(1)
    dlg.cells.item(0, 1).setText("Bay")
    dlg.cells.item(3, 1).setText("18.00")
    assert dlg.options()["changes"] == [[0, "Bay"], [2, "18.00"]]
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    assert not editor.state["dirty"]
    dlg.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    out = tmp_path / "result.pdf"
    editor.save(out)
    wait(lambda: not editor.busy and out.exists())
    compare(out, styled_grid(["Bay", "North\nPier", "18.00"], "center"))


def test_packaged_resize_reference(tmp_path):
    from tests.frozen_layout import check, prepare

    src, out = tmp_path / "Packet.pdf", tmp_path / "Combined.pdf"
    prepare("rowresize", src)
    with closing(Session(src)) as s:
        options = args(s, [[0, "Pier\nEast"], [2, "39.75"]])
        options["row"] = 0
        edit(s, **options)
        s.save(out, Event())
    check("rowresize", src, out)
    with pytest.raises(AssertionError):
        check("rowresize", src, src)
