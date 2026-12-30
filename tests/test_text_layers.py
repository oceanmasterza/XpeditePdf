"""Visible and invisible text can combine into a plausible but false amount."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from apps.window import Window
from core import text_layers, translation
from core.engine import Session
from core.export import execute
from tests.ocr.test_projected_order import _paint, _sheet
from tests.test_desktop import wait
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app


def pair(path, angle=0, *, first=False, hidden="951", offset=0, mode=3):
    with pdf.open() as doc:
        for extra in (False, True):
            page = _sheet(doc, angle)
            _paint(page, 25, 23, "Quarterly")
            _paint(page, 25, 58, "Rent")
            for layer in (first, not first):
                if layer:
                    if extra:
                        page.insert_text(
                            pdf.Point(225 + offset, 58) * page.derotation_matrix,
                            hidden,
                            fontsize=13,
                            rotate=angle,
                            render_mode=mode,
                        )
                else:
                    _paint(page, 225, 58, "741")
        doc.save(path)
    return path


def pixels(doc, index):
    with closing(doc[index]) as sheet, closing(sheet.render(scale=2)) as raster:
        return raster.to_pil().tobytes()


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize(("hidden", "offset"), [("741", 0), ("951", 0), ("9", 3)])
def test_same_pdfium_pixels_do_not_authorise_overlapping_text(
    angle, first, hidden, offset, tmp_path, monkeypatch
):
    path = pair(tmp_path / "Rent.pdf", angle, first=first, hidden=hidden, offset=offset)
    original = path.read_bytes()
    with closing(pdfium.PdfDocument(path)) as check:
        assert pixels(check, 0) == pixels(check, 1)
    monkeypatch.setattr(translation, "translate_checked", pytest.fail)
    with closing(Session(path)) as session:
        safe, _ = session.render(0, 1)
        assert "layer_warning" not in safe and "741" in [w[4] for w in safe["words"]]
        bad, _ = session.render(1, 1)
        assert bad["layer_warning"] and not bad["words"]
        for selected in ("", "951 741"):
            with pytest.raises(ValueError, match="Page 2 may contain overlapping text"):
                execute(
                    "translate",
                    session,
                    Event(),
                    None,
                    pair="en-es",
                    index=1,
                    text=selected,
                )
        assert not session.state()["dirty"]
    assert path.read_bytes() == original


@pytest.mark.parametrize("fmt", ["txt", "json", "bilingual"])
def test_unsafe_page_in_a_range_does_not_publish_partial_output(tmp_path, fmt, monkeypatch):
    path = pair(tmp_path / "Loan.pdf")
    before = path.read_bytes()
    target = tmp_path / ("Copy.html" if fmt == "bilingual" else "Copy." + fmt)
    opts = dict(first=0, last=2, path=str(target))
    action = "export"
    if fmt == "bilingual":

        def iterate(pages, *_args, **_opts):
            yield from pages

        def write(path, results, *_args, **_opts):
            list(results)
            pytest.fail("Reached end of unsafe range")

        monkeypatch.setattr(translation, "translate_pages", iterate)
        monkeypatch.setattr(translation, "export_html", write)
        action = "bilingual"
        opts["pair"] = "en-es"
    else:
        opts["fmt"] = fmt
    with closing(Session(path)) as session:
        with pytest.raises(ValueError, match="Page 2 may contain overlapping text"):
            execute(action, session, Event(), lambda *_: None, **opts)
    assert not target.exists() and not list(tmp_path.rglob(".pdf-work-*"))
    assert path.read_bytes() == before


def test_real_pack_declines_whole_document_after_valid_page(tmp_path):
    if not translation.available("en-es"):
        pytest.skip("Optional translation pack required")
    path = pair(tmp_path / "Report.pdf")
    target = tmp_path / "Report.html"
    raw = path.read_bytes()
    with closing(Session(path)) as session:
        with pytest.raises(ValueError, match="Page 2 may contain overlapping text"):
            execute(
                "bilingual",
                session,
                Event(),
                lambda *_: None,
                pair="en-es",
                first=0,
                last=2,
                path=str(target),
                illustrated=True,
            )
    assert (
        path.read_bytes() == raw and not target.exists() and not list(tmp_path.rglob(".pdf-work-*"))
    )


@pytest.mark.parametrize("mode", [3, 4, 5, 6, 7, "alpha"])
@pytest.mark.parametrize("first", [True, False])
def test_unpainted_suffix_and_clipping_only_text_are_unsafe(mode, first):
    with pdf.open() as doc:
        page = _sheet(doc, 0)
        suffix = 30 + pdf.get_text_length("1234", fontsize=13)
        for visible in (first, not first):
            if visible:
                _paint(page, 30, 70, "1234")
            else:
                opacity = mode == "alpha"
                page.insert_text(
                    (suffix + 1, 70),
                    "5678",
                    fontsize=13,
                    render_mode=0 if opacity else mode,
                    fill_opacity=0 if opacity else 1,
                )
        with pytest.raises(ValueError, match="Page 1 may contain"):
            text_layers.require_separate(page, Event())


@pytest.mark.parametrize("angle", [0, 90])
@pytest.mark.parametrize("offset", [0.0, 0.01, 0.1, 1.0])
def test_same_trace_command_can_repeat_an_amount(tmp_path, angle, offset):
    from reportlab.pdfgen.canvas import Canvas

    path = tmp_path / "Duplicate amounts.pdf"
    deck = Canvas(str(path), pagesize=(300, 200), invariant=True)
    deck.translate(100, 100)
    deck.rotate(angle)
    deck.setFont("Helvetica", 13)
    line = deck.beginText(0, 0)
    line.setTextRenderMode(3)
    line.textOut("1234")
    line.setTextOrigin(offset, 0)
    line.textOut("5678")
    deck.drawText(line)
    deck.save()
    with pdf.open(path) as doc:
        with pytest.raises(ValueError, match="Page 1 may contain"):
            text_layers.require_separate(doc[0], Event())


def test_disjoint_scan_avoids_grid_only_for_proven_rows(monkeypatch):
    with pdf.open() as doc:
        page = doc.new_page()
        for i in range(48):
            page.insert_text((30, 60 + i * 14), f"Rent due {i}    159.00", render_mode=3)
        runs = text_layers.text_trace(page)
        assert text_layers._separate_rows(runs, None)
        assert not text_layers._separate_rows(runs + runs, None)
        assert not text_layers._separate_rows([dict(runs[0], type=0)], None)
        assert not text_layers._separate_rows([dict(runs[0], dir=(0, 1))], None)
        monkeypatch.setattr(text_layers, "floor", lambda *_: pytest.fail("Unexpected grid"))
        assert not text_layers.uncertain(page)


def test_duplicate_ocr_layer_without_any_visible_text():
    with pdf.open() as doc:
        page = _sheet(doc, 90)
        _paint(page, 30, 55, "Invoice 112", hidden=True)
        assert not text_layers.uncertain(page)
        _paint(page, 30, 55, "Invoice 111", hidden=True)
        assert text_layers.uncertain(page)


def test_separate_layers_and_same_number_outside_crop(tmp_path):
    with pdf.open() as doc:
        page = _sheet(doc, 0)
        _paint(page, 25, 45, "Visible heading")
        _paint(page, 50, 64, "Invoice 113", hidden=True)
        _paint(page, 208, 62, "Hidden", hidden=True)
        _paint(page, 208, 62, "Hidden")
        page.set_cropbox(pdf.Rect(0, 0, 190, 100))
        assert not text_layers.uncertain(page)
        page.set_cropbox(pdf.Rect(0, 0, 320, 192))
        assert text_layers.uncertain(page)


def test_inspection_fault_limits_and_cancel(monkeypatch):
    with pdf.open() as doc:
        page = _sheet(doc, 0)
        _paint(page, 25, 45, "Tip", hidden=True)
        cancel = Event()
        cancel.set()
        with pytest.raises(InterruptedError):
            text_layers.require_separate(page, cancel)
        cancel.clear()
        monkeypatch.setattr(text_layers, "text_trace", lambda _: [])
        assert text_layers.uncertain(page)
        for chars in ([(48, 1, (0, 0), (1, 1, 100000, 100000))], [None] * 125001):
            monkeypatch.setattr(
                text_layers, "text_trace", lambda _, c=chars: [dict(type=3, chars=c)]
            )
            assert text_layers.uncertain(page)


def test_real_worker_notice_follows_page_switch(app, tmp_path, monkeypatch):
    path = pair(tmp_path / "Quarterly report.pdf")
    raw = path.read_bytes()
    window = Window()
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.resize(900, 550)
    monkeypatch.setattr(window, "show_error", pytest.fail)
    try:
        window.show()
        window.open_file(path)
        wait(lambda: window.ready)
        window.goto(1)
        wait(lambda: window.ready and window.index == 1)
        assert window.canvas.data["words"] == [] and not window.canvas.selected
        alert = window.ink_notice
        assert alert.isVisible() and "Text layers may overlap" in alert.text()
        assert "Page 2" in alert.accessibleName() and "951" not in alert.text()
        window.toggle_flow()
        QTest.qWait(30)
        assert alert.isVisible()
        window.goto(0)
        wait(lambda: window.ready and window.index == 0)
        assert not alert.isVisible() and window.canvas.data["words"]
    finally:
        window.bridge.stop()
        window.hide()
        window.deleteLater()
        QTest.qWait(10)
    assert path.read_bytes() == raw
