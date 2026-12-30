"""Independent regressions for preserved text, link and print semantics."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from PIL import Image
from PySide6.QtGui import QPageRanges
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from apps import printing
from core.engine import Session


def replace_first(session):
    word = next(w for w in session.render(0, 1)[0]["words"] if w[4] == "library")
    session.edit("replace", 0, Event(), lambda *_: None, rects=[word[:4]], value="school")


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_linked_text_is_protected(tmp_path, angle):
    path = tmp_path / "link.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 60), "Visit library today")
        page.insert_link(
            {
                "kind": pdf.LINK_URI,
                "from": page.search_for("library")[0],
                "uri": "https://example.com/",
            }
        )
        page.set_rotation(angle)
        doc.save(path)
    before = path.read_bytes()
    with closing(Session(path)) as session:
        links = session.doc[0].get_links()
        assert len(links) == 1
        with pytest.raises(ValueError, match="(?i)link"):
            replace_first(session)
        assert session.doc[0].get_links() == links
        assert "library" in session.doc[0].get_text()
        assert not session.state()["dirty"]
    assert path.read_bytes() == before


@pytest.mark.parametrize("same_word", [True, False])
def test_unselected_overlapping_word_survives(tmp_path, same_word):
    path = tmp_path / "overlap.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 60), "library")
        if same_word:
            page.insert_text((40, 60), "library")
        else:
            page.insert_text((45, 63), "test")
        doc.save(path)
    with closing(Session(path)) as session:
        original = session.doc[0].get_text("words")
        assert len(original) == 2
        with pytest.raises(ValueError):
            replace_first(session)
        assert session.doc[0].get_text("words") == original
        assert not session.state()["dirty"]


def test_print_and_view_obey_different_annotation_flags(tmp_path):
    path = tmp_path / "print.pdf"
    printable = pdf.PDF_ANNOT_IS_PRINT
    with pdf.open() as doc:
        page = doc.new_page(width=300, height=300)
        for x, flags in ((20, 0), (100, printable), (180, printable | pdf.PDF_ANNOT_IS_NO_VIEW)):
            mark = page.add_rect_annot(pdf.Rect(x, 20, x + 75, 70))
            mark.set_colors(stroke=(1, 0, 0), fill=(1, 0, 0))
            mark.set_flags(flags)
            mark.update()
        doc.save(path)
    with closing(Session(path)) as session:

        def sample(printing):
            data, raw = session.render(0, 1, printing=printing)
            assert len(raw) == data["width"] * data["height"] * 3
            image = Image.frombytes("RGB", (data["width"], data["height"]), raw)
            return [image.getpixel((x, 45)) for x in (50, 130, 210)]

        red, white = (255, 0, 0), (255, 255, 255)
        assert sample(False) == [red, red, white]
        assert sample(True) == [white, red, red]


@pytest.fixture(scope="module")
def qt():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize(
    "selection,expected",
    [
        ("2-4", [1, 2, 3]),
        ("current", [2]),
        ("all", [0, 1, 2, 3, 4]),
        ("1,3-4", None),
        ("cancel", None),
        ("mismatched dpi", None),
    ],
)
def test_dialog_range_never_prints_unrequested_pages(
    printer_thread, qt, monkeypatch, selection, expected
):
    """Exercise Qt's real distinct enum types without displaying a dialog or printing."""
    window = QWidget()
    window.state = {"count": 5, "can_print": True}
    window.index = 2
    notices, jobs = [], []
    window.notify = notices.append

    class TestPrinter(QPrinter):
        def __init__(self, mode):
            super().__init__(mode)
            self.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            self.setPageOrder(QPrinter.PageOrder.FirstPageFirst)

        def physicalDpiX(self):
            return (
                self.physicalDpiY() * 2 if selection == "mismatched dpi" else super().physicalDpiX()
            )

    def accept(dialog):
        assert dialog.printRange() == QPrintDialog.PrintRange.PageRange
        assert dialog.fromPage() == dialog.toPage() == 3
        if selection == "cancel":
            return QDialog.DialogCode.Rejected
        if selection == "current":
            dialog.setPrintRange(QPrintDialog.PrintRange.CurrentPage)
        elif selection in ("all", "mismatched dpi"):
            dialog.setPrintRange(QPrintDialog.PrintRange.AllPages)
        else:
            dialog.printer().setPageRanges(QPageRanges.fromString(selection))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(printing, "QPrinter", TestPrinter)
    monkeypatch.setattr(printing, "_native", lambda device: True)
    monkeypatch.setattr(QPrintDialog, "exec", accept)

    try:
        selected = printing.choose(window)
        if selected:
            jobs.append(list(selected[1]))
        assert jobs == ([] if expected is None else [expected])
        assert bool(notices) == (selection in ("1,3-4", "mismatched dpi"))
    finally:
        window.deleteLater()
        qt.processEvents()
