import pytest
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from core.engine import Session


@pytest.fixture(autouse=True)
def private_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "sample — résumé.pdf"
    pdf = Canvas(str(path), pagesize=(612, 792), invariant=True)
    for n in range(1, 4):
        pdf.setFont("Helvetica-Bold", 22)
        pdf.drawString(60, 700, f"Field report {n}")
        pdf.setFont("Helvetica", 14)
        pdf.drawString(60, 640, "The library is open today.")
        pdf.drawString(60, 608, "Please check the invoice number.")
        if n == 2:
            pdf.drawImage(ImageReader(Image.new("RGB", (100, 80), "green")), 60, 390, 200, 160)
        pdf.showPage()
    pdf.save()
    return path


@pytest.fixture
def session(source):
    obj = Session(source)
    yield obj
    obj.close()


@pytest.fixture
def printer_thread():
    """Give offscreen QPrinter tests a Windows STA without changing the desktop."""
    import os

    if os.name != "nt" or os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        yield
        return

    import ctypes as c

    ole = c.WinDLL("ole32")
    ole.CoInitializeEx.argtypes = (c.c_void_p, c.c_uint32)
    ole.CoInitializeEx.restype = c.c_int32
    ole.CoUninitialize.argtypes = ()
    ole.CoUninitialize.restype = None
    # The first printer construction queries Windows devices even when
    # setOutputFormat(PdfFormat) follows immediately. Balance S_FALSE too.
    result = ole.CoInitializeEx(None, 2)
    if result not in (0, 1):
        raise OSError(f"Could not initialise printing test STA ({result:#x})")
    try:
        yield
    finally:
        ole.CoUninitialize()
