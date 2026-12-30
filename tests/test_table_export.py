"""Compare reviewed PDF values with the staged workbook and real Windows controls."""

import os
from contextlib import closing
from pathlib import Path
from threading import Event
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pymupdf as pdf
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog, QInputDialog

from apps.table_choice import TableChoice
from apps.theme import style
from apps.window import Window
from benchmarks.ledger import CREWS, DISPATCH, sheet
from core import table_export, xlsx
from core.engine import Session
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_text_choice import wait


@pytest.mark.parametrize("value", ["1", "-2", "44", "359", "(90)", "true", "null"])
def test_decline_unreliable_rotation_before_any_table_scan(tmp_path, ledger, monkeypatch, value):
    path = tmp_path / "Invalid orientation.pdf"
    with pdf.open(ledger) as doc:
        doc.xref_set_key(doc.page_xref(0), "Rotate", value)
        doc.save(path)
    original = path.read_bytes()
    monkeypatch.setattr(
        table_export.table_cells, "extract", lambda *_: pytest.fail("Unexpected extraction")
    )
    with closing(Session(path)) as session:
        with pytest.raises(ValueError):
            look(session)
        with pytest.raises(ValueError):
            choose(session, tmp_path / "Missing.xlsx", "0" * 64)
    assert not (tmp_path / "Missing.xlsx").exists() and path.read_bytes() == original


@pytest.mark.parametrize("spacing", [2, -5.5, None])
def test_only_authored_spacing_reaches_the_saved_workbook(tmp_path, spacing):
    from tests.test_table_cells import ROWS, invoice

    rows = [row[:] for row in ROWS]
    rows[1][1] = "000111"
    rows[2][1] = "   "
    source = tmp_path / "Letter spacing.pdf"
    output = tmp_path / "Letter spacing.xlsx"
    data = invoice(rows=rows, spacing=spacing)
    source.write_bytes(data)
    with closing(Session(source)) as session:
        if spacing is None:
            preview, _ = look(session)
            table = preview["tables"][0]
            assert table["rows"] == rows
            choose(session, output, table["token"])
            assert read_grid(output) == rows
        else:
            with pytest.raises(ValueError, match="spacing"):
                look(session)
            with pytest.raises(ValueError, match="spacing"):
                choose(session, output, "0" * 64)
            assert not output.exists()
    assert source.read_bytes() == data


def test_report_table_and_cell_for_ambiguous_text(ledger, monkeypatch):
    original = table_export.table_cells.extract

    def with_escape(*args):
        tables = original(*args)
        tables[1]["rows"][1][0] = "_x0041_"
        return tables

    monkeypatch.setattr(table_export.table_cells, "extract", with_escape)
    with closing(Session(ledger)) as session:
        with pytest.raises(ValueError, match=r"Table 2 on page 1.*Cell A2.*escape"):
            look(session)


def report(*_):
    pass


def look(session, **params):
    return table_export.inspect(
        session, Event(), report, **dict(dict(index=0, revision=0), **params)
    )


def choose(session, path, token, cancel=None, progress=report, **params):
    options = dict(index=0, revision=0, path=path, token=token)
    options.update(params)
    return table_export.save(session, cancel or Event(), progress, **options)


def read_grid(path):
    with ZipFile(path) as book:
        strings = [
            node.text
            for node in ET.fromstring(book.read("xl/sharedStrings.xml")).iterfind(".//{*}t")
        ]
        sheet = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
        assert sheet.find(".//{*}f") is None and sheet.find(".//{*}hyperlinks") is None
        result = []
        for row in sheet.iterfind(".//{*}row"):
            values = []
            for cell in row:
                value = cell.findtext("{*}v")
                if value is None:
                    values.append("")
                else:
                    assert cell.get("t") == "s"
                    values.append(strings[int(value)])
            result.append(values)
        assert set(strings) == {s for row in result for s in row if s}
        return result


def test_tall_cell_preview_warns_before_saving_every_line(tmp_path):
    from reportlab.pdfgen.canvas import Canvas

    source = tmp_path / "Tall record.pdf"
    dest = tmp_path / "Tall record.xlsx"
    lines = [f"Line {n:02d}  Item" for n in range(1, 49)]
    page = Canvas(str(source), pagesize=(400, 790), invariant=True)
    page.setLineWidth(0.6)
    page.grid([30, 136, 365], [754, 716, 32])
    page.setFont("Helvetica", 10)
    page.drawString(44, 731, "Record")
    page.drawString(150, 731, "Log")
    page.drawString(44, 695, "00042")
    for i, line in enumerate(lines):
        page.drawString(150, 695 - 14 * i, line)
    page.showPage()
    page.save()
    original = source.read_bytes()
    with closing(Session(source)) as session:
        table = look(session)[0]["tables"][0]
        assert table["clip_cells"] == ["B2"]
        assert table["rows"] == [["Record", "Log"], ["00042", "\n".join(lines)]]
        assert choose(session, dest, table["token"]) == dict(rows=2, columns=2)
        assert read_grid(dest) == table["rows"]
    assert source.read_bytes() == original


@pytest.fixture
def ledger(tmp_path):
    source = tmp_path / "Harbour ledger.pdf"
    data = sheet()
    source.write_bytes(data)
    yield source
    assert source.read_bytes() == data
    assert not list(tmp_path.rglob("*.dpapi")) and not list(tmp_path.rglob(".pdf-work-*"))


@pytest.mark.parametrize(
    "rotation,box",
    [
        (0, [34, 346, 506, 501]),
        (90, [147, 34, 302, 506]),
        (180, [34, 147, 506, 302]),
        (270, [346, 34, 501, 506]),
    ],
)
def test_visual_coords_and_save_without_mutating_the_open_page(ledger, tmp_path, rotation, box):
    src = tmp_path / "Turned.pdf"
    with pdf.open(ledger) as doc:
        doc[0].set_rotation(rotation)
        doc.save(src)
    original = src.read_bytes()
    with closing(Session(src)) as session:
        state = session.state()
        old = session.doc[0].get_pixmap().digest
        n = session.doc.xref_length()
        data, raster = look(session)
        assert (data["width"], data["height"]) == (raster.width, raster.height)
        assert (
            raster.digest == session.doc[0].get_pixmap(matrix=pdf.Matrix(3, 3), annots=False).digest
        )
        assert data["tables"][1]["box"] == box
        for index, rows in enumerate((CREWS, DISPATCH)):
            item = data["tables"][index]
            assert item["rows"] == rows
            assert "clip_cells" not in item
            dest = tmp_path / f"Table {index}.xlsx"
            assert choose(session, dest, item["token"]) == dict(
                rows=len(rows), columns=len(rows[0])
            )
            assert read_grid(dest) == rows
        assert not session.doc.is_dirty and session.state() == state
        assert old == session.doc[0].get_pixmap().digest and session.doc.xref_length() == n
    assert src.read_bytes() == original


@pytest.mark.parametrize("phase", [0, 1, 2, 3, 4])
def test_cancelled_table_export(ledger, tmp_path, phase):
    dest = tmp_path / "Cancelled.xlsx"
    with closing(Session(ledger)) as session:
        token = look(session)[0]["tables"][1]["token"]
        cancel = Event()
        if phase == 0:
            cancel.set()

        def step(n, total):
            if n == phase:
                cancel.set()

        with pytest.raises(InterruptedError):
            choose(session, dest, token, cancel, step)
        assert not dest.exists() and not session.doc.is_dirty


@pytest.mark.parametrize(
    "which",
    [
        "before",
        "row",
        "position",
        "rotation",
        "corrupt",
        "source",
        "occupied",
        "wrong extension",
        "race",
    ],
)
def test_selection_must_match_and_publisher_must_verify(ledger, tmp_path, monkeypatch, which):
    dest = tmp_path / ("Changed.txt" if which == "wrong extension" else "Changed.xlsx")
    with closing(Session(ledger)) as session:
        token = look(session)[0]["tables"][1]["token"]
        if which == "before":
            token = "0" * 64
        elif which in ("row", "position"):
            original = table_export.table_cells.extract

            def altered(page, cancel):
                tables = original(page, cancel)
                if which == "row":
                    tables[1]["rows"][1][0] = "123"
                else:
                    tables[1]["box"][0] += 1
                return tables

            monkeypatch.setattr(table_export.table_cells, "extract", altered)
        elif which == "rotation":
            session.edit("rotate", 0, Event(), None, angle=90)
        elif which == "corrupt":
            monkeypatch.setattr(xlsx, "write", lambda out, *args: out.write(b"wrong"))
        elif which == "occupied":
            dest.write_bytes(b"keep")

        def step(n, total):
            if n == 4 and which == "source":
                session.stamp = None
            if n == 4 and which == "race":
                dest.write_bytes(b"keep")

        with pytest.raises((RuntimeError, ValueError, FileExistsError)):
            choose(session, dest, token, progress=step)
        if which in ("race", "occupied"):
            assert dest.read_bytes() == b"keep"
        else:
            assert not dest.exists()
        if which == "rotation":
            session.journal.clear()


@pytest.mark.parametrize(
    "bad", [dict(index=True), dict(index=1), dict(index=-1), dict(revision=1), dict(revision=False)]
)
def test_stale_or_invalid_preview(ledger, bad):
    with closing(Session(ledger)) as session, pytest.raises(ValueError):
        look(session, **bad)


@pytest.mark.parametrize("fault", ["links", "note", "layers", "too large", "form", "blank"])
def test_unsupported_page(ledger, tmp_path, fault):
    path = tmp_path / "Unsafe.pdf"
    with pdf.open(ledger) as doc:
        page = doc[0]
        if fault == "links":
            page.insert_link(dict(kind=pdf.LINK_GOTO, page=0, **{"from": pdf.Rect(5, 5, 20, 20)}))
        elif fault == "note":
            page.add_text_annot((20, 20), "Note")
        elif fault == "form":
            doc.xref_set_key(doc.pdf_catalog(), "AcroForm", "<< /Fields [] >>")
        elif fault == "layers":
            doc.add_ocg("Layer")
        elif fault == "blank":
            page.set_contents(page.get_contents()[0])
            doc.update_stream(page.get_contents()[0], b" ")
        else:
            doc.xref_set_key(page.xref, "UserUnit", "5")
        doc.save(path)
    with closing(Session(path)) as session, pytest.raises(ValueError):
        look(session)


@pytest.mark.parametrize("dark", [True, False])
def test_editor_review_second_table_and_retry(app, ledger, tmp_path, monkeypatch, dark):
    win = Window(editor=True)
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    style(win, dark)
    win.dark = dark
    errors = []
    monkeypatch.setattr(win, "show_error", errors.append)
    taken = tmp_path / "Exists.xlsx"
    taken.write_bytes(b"keep")
    target = tmp_path / "Chosen.xlsx"
    answers = iter(["", str(taken), str(target.with_suffix(""))])

    def output(dlg, title, name, *args, **kwargs):
        assert isinstance(dlg, TableChoice) and title == "Save XLSX"
        assert Path(name).name == "Harbour ledger - page 1 table 2.xlsx"
        return next(answers), ""

    def fmt(window, caption, text, choices, *args):
        assert window is win and caption == "Export" and "XLSX" in choices
        return "XLSX", True

    monkeypatch.setattr(QFileDialog, "getSaveFileName", output)
    monkeypatch.setattr(QInputDialog, "getItem", fmt)

    def settle():
        wait(lambda: errors or win.bridge.dead or (win.ready and not win.busy))
        assert not errors and not win.bridge.dead, errors

    try:
        win.show()
        win.open_file(ledger)
        settle()
        old = win.state.copy()
        win.export_dialog()
        settle()
        dlg = win.findChild(TableChoice)
        assert dlg and dlg.isVisible(), win.note.toolTip()
        assert dlg.model.index(0, 0).data() == "Crew"
        QTest.keyClick(dlg.combo, Qt.Key.Key_Down)
        assert dlg.combo.currentIndex() == 1 and dlg.model.rowCount() == 5
        dlg.table.setCurrentIndex(dlg.model.index(1, 2))
        assert dlg.address.text() == "C2" and dlg.value.toPlainText() == "=1+2"
        if folder := os.environ.get("TABLE_CAPTURE"):
            QTest.qWait(50)
            assert dlg.grab().save(str(Path(folder) / f"ledger-{dark}.png"))
        for attempt in range(2):
            dlg.save.click()
            settle()
            assert dlg.combo.currentIndex() == 1 and dlg.save.isEnabled()
            assert not target.exists() and taken.read_bytes() == b"keep"
            if attempt:
                assert dlg.problem.isVisible() and "already in use" in dlg.problem.toPlainText()
        dlg.save.click()
        settle()
        assert target.is_file(), win.note.toolTip()
        assert read_grid(target) == DISPATCH
        assert win.state == old and win.note.toolTip() == "Exported 5 rows and 4 columns to Excel."
    finally:
        win.bridge.stop(discard=True)
        win.hide()
        win.deleteLater()
        app.processEvents()
