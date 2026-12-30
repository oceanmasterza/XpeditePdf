"""A margin crossing the first digit must not export a different price."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from core import read_aloud, table_export
from core.engine import Session
from core.export import execute
from core.text_layers import cuts_number
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_page_crop_dialog import crop as crop
from tests.test_page_crop_dialog import reader as reader
from tests.test_page_crop_dialog import start
from tests.test_text_choice import app as app


def source(path, rotation=0, mode=0):
    with pdf.open() as doc:
        page = doc.new_page(width=400, height=300)
        page.insert_text((140, 125), "9375.35", fontsize=20, fontname="cour", render_mode=mode)
        page.set_rotation(rotation)
        doc.save(path)
    return path


def cut(session, left):
    sides = [left, 0, 0, 0]
    turns = session.doc[0].rotation // 90
    session.edit("crop_page", 0, Event(), None, margins=sides[-turns:] + sides[:-turns])


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("mode", [0, 3])
@pytest.mark.parametrize("left", [380, 405])
def test_numeric_cut_blocked_after_save_and_reopen(tmp_path, rotation, mode, left):
    path = source(tmp_path / "Bill.pdf", rotation, mode)
    original = path.read_bytes()
    copy = tmp_path / "Crop.pdf"
    cancel = Event()
    with closing(Session(path)) as session:
        assert not cuts_number(session.doc[0])
        cut(session, left)
        data, raster = session.render(0, 1)
        assert data["crop_warning"] and raster and not data["words"]
        session.edit("undo", 0, cancel, None)
        assert session.render(0, 1)[0]["words"][0][4] == "9375.35"
        session.edit("redo", 0, cancel, None)
        session.save(copy, cancel)
    with closing(Session(copy)) as session:
        assert session.render(0, 1)[0]["crop_warning"]
        with pytest.raises(ValueError, match="cut through a number"):
            read_aloud.read(session, cancel, index=0, revision=0)
        with pytest.raises(ValueError, match="cut through a number"):
            table_export.inspect(session, cancel, lambda *_: None, index=0, revision=0)
        with pytest.raises(ValueError, match="cut through a number"):
            execute("translate", session, cancel, None, pair="en-es", text="", index=0)
        for fmt in ("txt", "json", "docx"):
            target = tmp_path / ("Unreliable." + fmt)
            with pytest.raises(ValueError, match="cut through a number"):
                execute(
                    "export",
                    session,
                    cancel,
                    lambda *_: None,
                    fmt=fmt,
                    first=0,
                    last=1,
                    path=str(target),
                )
            assert not target.exists()
    assert path.read_bytes() == original
    with closing(PdfReader(copy, strict=True)) as doc:
        assert doc.pages[0].extract_text().strip() == "9375.35"


@pytest.mark.parametrize("left", [100, 575])
def test_uncut_numbers_remain_separate_from_fully_hidden_margins(tmp_path, left):
    path = source(tmp_path / "Bill.pdf", rotation=90)
    with closing(Session(path)) as session:
        cut(session, left)
        page, _ = session.render(0, 1)
        assert not page.get("crop_warning")
        if left == 100:
            assert page["words"][0][4] == "9375.35"
        else:
            assert not page["words"]


def test_adjustment_notice_and_retain_invalid_entry(crop):
    _, doc = crop
    doc.canvas.data["words"] = [[140, 106, 224, 131, "9375.35"]]
    doc.canvas.data["size"] = [400, 300]
    dialog = start(doc)
    dialog.fill([405, 0, 0, 0])
    assert "crosses text" in dialog.tip.text()
    dialog.fill([100, 0, 0, 0])
    assert "crosses text" not in dialog.tip.text()
    dialog.fields[0].setText("100.0")
    view = dialog.view
    assert not view.isEnabled() and not dialog.apply.isEnabled()
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=view.retained().bottomRight().toPoint())
    assert dialog.fields[0].text() == "100.0" and not dialog.apply.isEnabled()
    assert "one decimal" in dialog.tip.text()
    dialog.reject()
