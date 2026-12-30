"""One flattened page, lossless WebP framing, independent pixels and failed publication."""

from contextlib import closing
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pytest
from PIL import Image

from core import storage, webp_export
from core.engine import Session
from core.export import execute


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "Test.pdf"
    with pdf.open() as doc:
        doc.new_page(width=16, height=12)
        page = doc.new_page(width=421.5, height=276.5)
        page.draw_rect((72, 105, 388, 250), fill=(0.2, 0.7, 0.8), fill_opacity=0.5)
        page.insert_text((25, 68), "Project 7412", fontsize=22)
        page.draw_line((30, 140), (300, 220), color=(0.9, 0.1, 0.2), width=5)
        doc.set_metadata({"title": "Do not embed the document title"})
        doc.save(path)
    return path


def _export(session, target, *, fmt="webp", cancel=None, first=1):
    return execute(
        "export",
        session,
        cancel or Event(),
        lambda *_: None,
        fmt=fmt,
        path=str(target),
        first=first,
        last=2,
    )


def _qt_check(path, pix):
    # Headless Qt image plugin. No QApplication or window is needed.
    from PySide6.QtGui import QImage, QImageReader

    reader = QImageReader(str(path))
    assert reader.canRead() and reader.format() == b"webp" and reader.imageCount() == 1
    image = reader.read()
    assert (image.width(), image.height()) == (pix.width, pix.height)
    assert not image.hasAlphaChannel()
    rgb = image.convertToFormat(QImage.Format.Format_RGB888)
    # Each Qt row can have alignment bytes even for opaque 24-bit output.
    for row in range(pix.height):
        start = row * rgb.bytesPerLine()
        assert (
            rgb.constBits()[start : start + pix.stride]
            == pix.samples_mv[row * pix.stride : (row + 1) * pix.stride]
        )


@pytest.mark.parametrize("fallback", [False, True])
def test_rotated_annotation_matches_native_pixels_png_and_qt(
    source, tmp_path, monkeypatch, fallback
):
    if fallback:
        monkeypatch.setattr(storage, "_protected_staging", lambda _: False)
    out, png = tmp_path / "Feuille été.WEBP", tmp_path / "Check.png"
    before = source.read_bytes()
    with closing(Session(source)) as session:
        session.edit("rotate", 1, Event(), None, angle=90)
        word = session.render(1, 1)[0]["words"][0]
        session.edit("highlight", 1, Event(), None, mark="highlight", rects=[word[:4]])
        try:
            state = session.state()
            page = session.doc[1]
            zoom = pdf.Matrix(2, 2)
            pix = page.get_pixmap(matrix=zoom)
            assert pix.samples != page.get_pixmap(matrix=zoom, annots=False).samples
            assert _export(session, out) == {"pages": 1}
            _export(session, png, fmt="png")
            assert session.state() == state and state["dirty"]
        finally:
            session.journal.clear()
    assert source.read_bytes() == before
    data = out.read_bytes()
    assert data[:4] == b"RIFF" and data[8:16] == b"WEBPVP8L"
    assert len(data) == int.from_bytes(data[4:8], "little") + 8
    assert b"Do not embed the document title" not in data
    with Image.open(out) as result, Image.open(png) as reference:
        assert result.format == "WEBP" and result.mode == "RGB" and not result.is_animated
        assert result.size == reference.size == (553, 843)
        assert result.tobytes() == reference.tobytes() == pix.samples
        assert not {"exif", "icc_profile", "xmp"}.intersection(result.info)
    _qt_check(out, pix)


def test_long_thin_page_uses_same_scale_as_png(tmp_path):
    src = tmp_path / "Long.pdf"
    with pdf.open() as doc:
        doc.new_page()
        page = doc.new_page(width=8000, height=14)
        page.draw_line((0, 7), (8000, 7), color=(0.2, 0.4, 0.8))
        doc.save(src)
    with closing(Session(src)) as session:
        _export(session, tmp_path / "One.webp")
        _export(session, tmp_path / "Two.png", fmt="png")
    with Image.open(tmp_path / "One.webp") as a, Image.open(tmp_path / "Two.png") as b:
        assert a.size == b.size == (12000, 21)
        assert a.tobytes() == b.tobytes()


def test_tiny_uniform_page_and_borrowed_stream():
    with pdf.open() as doc:
        pix = doc.new_page(width=1, height=1).get_pixmap()
    with BytesIO() as stream:
        webp_export.write(pix, stream, Event())
        assert not stream.closed
        with Image.open(stream) as result:
            assert result.size == (1, 1) and result.getpixel((0, 0)) == (255, 255, 255)
        data = stream.getvalue()
        with pytest.raises(ValueError, match="empty"):
            webp_export.write(pix, stream, Event())
        assert stream.getvalue() == data


@pytest.mark.parametrize("stage", ["before", "encode", "band", "short", "pixels"])
def test_cancellation_and_faults_never_publish(source, tmp_path, monkeypatch, stage):
    target = tmp_path / "Page.webp"
    before = source.read_bytes()
    cancel = Event()
    if stage == "before":
        cancel.set()
    save = Image.Image.save
    crop = Image.Image.crop

    def encode(image, stream, **options):
        if stage == "pixels":
            image.putpixel((1, 1), (0, 0, 0))
        save(image, stream, **options)
        if stage == "encode":
            cancel.set()
        if stage == "short":
            stream.truncate(stream.tell() - 1)

    def band(image, *args):
        part = crop(image, *args)
        if stage == "band":
            cancel.set()
        return part

    with closing(Session(source)) as session, monkeypatch.context() as patch:
        patch.setattr(Image.Image, "save", encode)
        patch.setattr(Image.Image, "crop", band)
        error = ValueError if stage in ("short", "pixels") else InterruptedError
        with pytest.raises(error):
            _export(session, target, cancel=cancel)
    assert source.read_bytes() == before and not target.exists()
    assert not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize(
    "fault", ["magic", "lossy", "size", "alpha", "version", "padding", "extra"]
)
def test_decline_invalid_or_extended_framing(fault):
    with pdf.open() as doc:
        pix = doc.new_page(width=1, height=1).get_pixmap()
    with BytesIO() as stream:
        webp_export.write(pix, stream, Event())
        data = bytearray(stream.getvalue())
    if fault == "extra":
        data.extend(b"XMP \x04\0\0\0test")
        data[4:8] = (len(data) - 8).to_bytes(4, "little")
    elif fault == "padding":
        assert int.from_bytes(data[16:20], "little") % 2 == 1
        data[-1] = 1
    elif fault == "lossy":
        data[12:16] = b"VP8 "
    else:
        index, mask = {"magic": (20, 1), "size": (21, 1), "alpha": (24, 16), "version": (24, 32)}[
            fault
        ]
        data[index] ^= mask
    with pytest.raises(ValueError, match="verification"):
        webp_export._verify(pix, BytesIO(data), Event())


def test_decline_alpha_wrong_colour_space_and_missing_codec(monkeypatch):
    with pdf.open() as doc:
        page = doc.new_page(width=10, height=12)
        for pix in (page.get_pixmap(alpha=True), page.get_pixmap(colorspace=pdf.csGRAY)):
            with pytest.raises(ValueError, match="opaque RGB"):
                webp_export.write(pix, BytesIO(), Event())
        monkeypatch.setattr(webp_export.WebPImagePlugin, "SUPPORTED", False)
        with pytest.raises(ValueError, match="unavailable"):
            webp_export.write(page.get_pixmap(), BytesIO(), Event())


def test_single_page_new_destination_only(source, tmp_path):
    target = tmp_path / "Prior.webp"
    target.write_bytes(b"Keep this")
    with closing(Session(source)) as session:
        with pytest.raises(FileExistsError):
            _export(session, target)
        with pytest.raises(ValueError, match="one page"):
            _export(session, tmp_path / "Both.webp", first=0)
        with pytest.raises(ValueError, match="webp"):
            _export(session, tmp_path / "Wrong.png")
    assert target.read_bytes() == b"Keep this" and not list(tmp_path.glob(".pdf-work-*"))
