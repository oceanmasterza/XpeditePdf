"""R14. Render a hidden preview widget and a PDF-only Qt device independently."""

from contextlib import closing
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QMarginsF
from PySide6.QtGui import QImage, QPageLayout, QPageSize
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import QApplication

from apps.print_preview import Sheet
from apps.printing import PrintJob
from core.engine import Session
from tests.print_reference import LETTER, MARGINS, make_source, verify_output, verify_sheet


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def document(app, tmp_path):
    path = make_source(tmp_path / "R14 mixed.pdf")
    original = path.read_bytes()
    with closing(Session(path)) as session:
        before = session.state()
        yield session
        assert before == session.state()
    assert path.read_bytes() == original


def layout(paper, margins):
    return QPageLayout(
        QPageSize(QPageSize.PageSizeId.Letter),
        QPageLayout.Orientation.Portrait if paper == LETTER else QPageLayout.Orientation.Landscape,
        QMarginsF(*margins),
        QPageLayout.Unit.Point,
    )


def raster(session, **request):
    data, raw = session.render(printing=True, **request)
    w, h = data["width"], data["height"]
    data["image"] = QImage(raw, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
    return data


def report(kind, mode, paper, metrics):
    peak = max(m["mean_rgb"] for m in metrics)
    edge = max(m["edge_error_px"] for m in metrics)
    print(f"{kind} {mode} {paper} sheets={len(metrics)} max edge={edge}px max RGB={peak:.3f}")


@pytest.mark.parametrize("paper", [LETTER, LETTER[::-1]])
@pytest.mark.parametrize("mode", ["fit", "shrink"])
def test_preview_pixels(document, paper, mode):
    # Paint the actual hidden Sheet. Different amounts of surrounding space
    # exercise the viewport offset without including the shadow in the reference.
    sheet = Sheet(dark=mode == "shrink")
    sheet.mode = mode
    sheet.paper = layout(paper, MARGINS)
    left, top = (65, 20) if paper == LETTER else (20, 73)
    sheet.resize(paper[0] + left * 2, paper[1] + top * 2)
    reports = []
    try:
        for i in range(4):
            sheet.data = raster(document, index=i, zoom=4, preview=True)
            image = QImage(sheet.size(), QImage.Format.Format_RGB32)
            sheet.render(image)
            reports.append(
                verify_sheet(
                    document.path,
                    i,
                    image.copy(left, top, *paper),
                    paper=paper,
                    margins=MARGINS,
                    mode=mode,
                )
            )
    finally:
        sheet.data = None
        sheet.deleteLater()
    report("preview", mode, paper, reports)


@pytest.mark.parametrize(
    "mode,paper,margins,indices",
    [
        ("fit", LETTER, MARGINS, range(4)),
        ("fit", LETTER[::-1], MARGINS, range(3, -1, -1)),
        ("shrink", LETTER, MARGINS, range(3, -1, -1)),
        ("shrink", LETTER[::-1], MARGINS, range(4)),
        ("fit", LETTER, (0, 0, 0, 0), range(1, 3)),
    ],
)
def test_print_job_pdf_pixels(printer_thread, document, tmp_path, mode, paper, margins, indices):
    output = tmp_path / "print.pdf"
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setOutputFileName(str(output))
    printer.setResolution(144)
    assert printer.setPageLayout(layout(paper, margins))
    assert printer.outputFormat() == QPrinter.OutputFormat.PdfFormat
    assert printer.outputFileName() == str(output)
    assert not printer.fullPage()
    pending = []
    messages = []

    def enqueue(action, callback, title, **options):
        assert action == "print_page" and not pending
        pending.append((callback, options))

    host = SimpleNamespace(
        busy=False,
        print_job=None,
        state=document.state(),
        path=document.path,
        model=SimpleNamespace(epoch=1),
        workspace=None,
        bridge=SimpleNamespace(dead=False, stopping=False),
        job=enqueue,
        controls=lambda: None,
        error=pytest.fail,
        notify=messages.append,
    )
    job = PrintJob(host, printer, indices, mode)
    try:
        job.start()
        for index in indices:
            callback, options = pending.pop()
            assert options["index"] == index
            if index == indices[0]:
                assert options["print_through"] == indices[-1]
            else:
                assert "print_through" not in options
            callback(raster(document, **options))
        assert not pending and not job.painter.isActive()
        assert host.print_job is None and messages and job.position == len(indices)
    finally:
        if job.painter.isActive():
            job.abort()
    reports = verify_output(document.path, output, indices, paper=paper, margins=margins, mode=mode)
    report("PDF", mode, paper, reports)


@pytest.mark.parametrize(
    "n,paper,booklet",
    [(2, LETTER, False), (2, LETTER[::-1], False), (4, LETTER, False), (2, LETTER[::-1], True)],
)
def test_multi_page_layout(printer_thread, app, tmp_path, n, paper, booklet, monkeypatch):
    import pymupdf as pdf
    import pypdfium2 as pdfium

    source = tmp_path / "colors.pdf"
    output = tmp_path / "imposed.pdf"
    colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (200, 120, 0), (0, 180, 200)]
    with pdf.open() as doc:
        for i, rgb in enumerate(colors):
            page = doc.new_page(width=200 + i * 12, height=170 + i * 20)
            page.draw_rect(page.rect, fill=tuple(v / 255 for v in rgb), color=None)
            page.set_rotation(i % 4 * 90)
        doc.save(source)
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setOutputFileName(str(output))
    printer.setResolution(144)
    margins = (18, 18, 18, 18)
    assert printer.setPageLayout(layout(paper, margins))
    requests = []

    def enqueue(action, cb, title, **kw):
        requests.append((cb, kw))

    indices = range(5) if booklet else range(4, -1, -1)
    if booklet:
        monkeypatch.setattr(printer, "duplex", lambda: QPrinter.DuplexMode.DuplexShortSide)
    slots = [None, 0, 1, None, None, 2, 3, 4] if booklet else list(indices) + [None] * ((-5) % n)
    with closing(Session(source)) as session:
        host = SimpleNamespace(
            busy=False,
            print_job=None,
            state=session.state(),
            path=source,
            model=SimpleNamespace(epoch=1),
            workspace=None,
            bridge=SimpleNamespace(dead=False, stopping=False),
            job=enqueue,
            controls=lambda: None,
            error=pytest.fail,
            notify=lambda *_: None,
        )
        job = PrintJob(host, printer, indices, "fit", n, booklet)
        try:
            job.start()
            for index in indices:
                cb, kw = requests.pop()
                assert kw["index"] == index
                cb(raster(session, **kw))
            assert not requests and host.print_job is None
        finally:
            if job.painter.isActive():
                job.abort()
    cols = 2 if n == 4 or paper[0] > paper[1] else 1
    rows = n // cols
    with closing(pdfium.PdfDocument(output)) as saved:
        assert len(saved) == len(slots) // n
        for side in range(len(saved)):
            with closing(saved[side]) as page, closing(page.render()) as raster_image:
                image = raster_image.to_pil().convert("RGB")
                for cell in range(n):
                    position = side * n + cell
                    expected = (
                        colors[slots[position]] if slots[position] is not None else (255, 255, 255)
                    )
                    point = (
                        int(paper[0] * (cell % cols + 0.5) / cols),
                        int(paper[1] * (cell // cols + 0.5) / rows),
                    )
                    assert image.getpixel(point) == pytest.approx(expected, abs=4)
                assert image.getpixel((paper[0] // 2, paper[1] // 2)) == (255, 255, 255)


def test_poster_panels(printer_thread, app, tmp_path):
    import pymupdf as pdf
    import pypdfium2 as pdfium

    source = tmp_path / "poster.pdf"
    output = tmp_path / "panels.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=1134, height=1494)
        for i, color in enumerate(((1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 0))):
            x, y = i % 2 * 567, i // 2 * 747
            page.draw_rect((x, y, x + 567, y + 747), color=None, fill=color)
        doc.save(source)
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setOutputFileName(str(output))
    printer.setResolution(144)
    assert printer.setPageLayout(layout(LETTER, (18, 18, 18, 18)))
    requests = []
    with closing(Session(source)) as session:
        host = SimpleNamespace(
            busy=False,
            print_job=None,
            state=session.state(),
            path=source,
            model=SimpleNamespace(epoch=1),
            workspace=None,
            bridge=SimpleNamespace(dead=False, stopping=False),
            job=lambda _, cb, title, **kw: requests.append((cb, kw)),
            controls=lambda: None,
            error=pytest.fail,
            notify=lambda *_: None,
        )
        job = PrintJob(host, printer, range(1), poster=True)
        try:
            job.start()
            cb, kw = requests.pop()
            assert kw["fit_points"] == [1134, 1494]
            cb(raster(session, **kw))
            assert not requests and not host.print_job
        finally:
            if job.painter.isActive():
                job.abort()
    with closing(pdfium.PdfDocument(output)) as saved:
        assert len(saved) == 4
        for i in range(4):
            with closing(saved[i]) as page, closing(page.render()) as result:
                image = result.to_pil().convert("RGB")
                assert image.size == LETTER
                for point in ((15, 400), (600, 400), (300, 15), (300, 780)):
                    assert image.getpixel(point) == (255, 255, 255)
                for x in (3, 12, 278, 562, 572):
                    for y in (3, 12, 344, 742, 752):
                        column = int(x + 558 * (i % 2) >= 567)
                        row = int(y + 738 * (i // 2) >= 747)
                        expected = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0))[
                            2 * row + column
                        ]
                        assert image.getpixel((x + 18, y + 18)) == pytest.approx(expected, abs=5)
