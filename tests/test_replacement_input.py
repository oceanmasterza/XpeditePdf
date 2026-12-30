"""Independent replacement image validation and physical orientation checks."""

from contextlib import closing
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image

from core.engine import Session

RED, GREEN, BLUE, YELLOW = (220, 21, 30), (15, 195, 48), (10, 37, 222), (233, 201, 17)
OLD = (110, 110, 110)


def _encoded(fmt, orientation=None, *, animated=False):
    pixels = Image.new("RGB", (64, 40), RED)
    pixels.paste(GREEN, (32, 0, 64, 20))
    pixels.paste(BLUE, (0, 20, 32, 40))
    pixels.paste(YELLOW, (32, 20, 64, 40))
    options = {}
    if orientation is not None:
        exif = Image.Exif()
        exif[274] = orientation
        options["exif"] = exif
    if animated:
        options.update(save_all=True, append_images=[Image.new("RGB", pixels.size, BLUE)])
    sink = BytesIO()
    pixels.save(sink, fmt, **options)
    return sink.getvalue()


@pytest.fixture
def original(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "page.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=300, height=222)
        ref = page.insert_image(
            (10, 10, 130, 202), pixmap=pdf.Pixmap(pdf.csRGB, 10, 16, bytes(OLD) * 160, False)
        )
        page.insert_image((160, 10, 280, 202), xref=ref)
        doc.save(path)
    return path, ref


def _replace(session, ref, path, single):
    extra = {"occurrence": 0} if single else {}
    session.edit("image", 0, Event(), lambda *_: None, xref=ref, path=str(path), **extra)


@pytest.mark.parametrize("single", [False, True], ids=["global", "one"])
@pytest.mark.parametrize("fmt", ["JPEG", "PNG"])
@pytest.mark.parametrize("orientation", [None, *range(1, 9)])
def test_replacement_has_upright_pixels(original, tmp_path, single, fmt, orientation):
    path, ref = original
    before = path.read_bytes()
    image = tmp_path / ("image." + fmt.lower())
    data = _encoded(fmt, orientation)
    image.write_bytes(data)
    output = tmp_path / "output.pdf"
    with closing(Session(path)) as s:
        _replace(s, ref, image, single)
        s.edit("undo", 0, Event(), lambda *_: None)
        assert s.doc[0].get_pixmap().pixel(40, 58) == OLD
        s.edit("redo", 0, Event(), lambda *_: None)
        s.save(output, Event())
    assert before == path.read_bytes() and image.read_bytes() == data
    # Top left, top right, bottom left, bottom right. No second EXIF decoder.
    expected = {
        1: (RED, GREEN, BLUE, YELLOW),
        2: (GREEN, RED, YELLOW, BLUE),
        3: (YELLOW, BLUE, GREEN, RED),
        4: (BLUE, YELLOW, RED, GREEN),
        5: (RED, BLUE, GREEN, YELLOW),
        6: (BLUE, RED, YELLOW, GREEN),
        7: (YELLOW, GREEN, BLUE, RED),
        8: (GREEN, YELLOW, RED, BLUE),
    }[orientation or 1]
    with (
        closing(pdfium.PdfDocument(output)) as doc,
        closing(doc[0]) as page,
        closing(page.render(scale=1)) as bitmap,
        closing(bitmap.to_pil()) as drawn,
        closing(drawn.convert("RGB")) as rgb,
    ):
        for x0, colors in ((10, expected), (160, (OLD,) * 4 if single else expected)):
            for (x, y), color in zip(
                ((30, 58), (90, 58), (30, 154), (90, 154)), colors, strict=True
            ):
                assert rgb.getpixel((x0 + x, y)) == pytest.approx(color, abs=6)


def _bad(case):
    if case == "animated":
        return _encoded("PNG", animated=True)
    if case == "bad-exif":
        return _encoded("JPEG", 9)
    if case == "short-jpeg":
        return _encoded("JPEG")[:-2]
    if case == "short-png":
        return _encoded("PNG")[:-1]
    if case == "bad-crc":
        broken = bytearray(_encoded("PNG"))
        broken[-13] ^= 1
        return bytes(broken)
    fmt = "PNG" if case == "two-png" else "JPEG"
    return _encoded(fmt) + _encoded(fmt)


@pytest.mark.parametrize(
    "case", ["animated", "bad-exif", "short-jpeg", "short-png", "bad-crc", "two-jpeg", "two-png"]
)
@pytest.mark.parametrize("single", [False, True], ids=["global", "one"])
def test_invalid_replacement_preserves_history(original, tmp_path, case, single):
    path, ref = original
    before = path.read_bytes()
    bad = tmp_path / "input.png"
    bad.write_bytes(_bad(case))
    with closing(Session(path)) as s:
        s.edit("rotate", 0, Event(), lambda *_: None, angle=90)
        state = s.state()
        (journal,) = tmp_path.rglob("*.dpapi")
        protected = journal.read_bytes()
        with pytest.raises((ValueError, OSError, SyntaxError)):
            _replace(s, ref, bad, single)
        assert s.state() == state and journal.read_bytes() == protected
        s.edit("undo", 0, Event(), lambda *_: None)
        assert s.doc[0].rotation == 0 and s.doc[0].get_pixmap().pixel(40, 58) == OLD
    assert path.read_bytes() == before


@pytest.mark.parametrize("fmt", ["JPEG", "PNG"])
def test_recovery_keeps_upright_result_if_photo_was_deleted(original, tmp_path, fmt):
    source, ref = original
    image = tmp_path / ("phone." + fmt.lower())
    image.write_bytes(_encoded(fmt, 6))
    with closing(Session(source)) as s:
        _replace(s, ref, image, True)
        appearance = s.doc[0].get_pixmap().samples
    image.unlink()
    with closing(Session(source)) as restored:
        (entry,) = restored.journal.scan()
        restored.recover(entry["id"], Event())
        assert restored.doc[0].get_pixmap().samples == appearance
        restored.journal.clear()


@pytest.mark.parametrize(
    "old", [_encoded("JPEG", 6), _encoded("PNG")[:-1]], ids=["rotated", "short"]
)
def test_legacy_photo_is_never_reinterpreted(original, tmp_path, old):
    source, ref = original
    before = source.read_bytes()
    with closing(Session(source)) as previous:
        previous.journal.write([dict(kind="image", page=0, xref=ref, image=old)])
    (journal,) = tmp_path.rglob("*.dpapi")
    protected = journal.read_bytes()
    with closing(Session(source)) as s:
        (entry,) = s.journal.scan()
        with pytest.raises(ValueError):
            s.recover(entry["id"], Event())
        assert not s.past and journal.read_bytes() == protected
        assert s.doc[0].get_pixmap().pixel(40, 58) == OLD
    assert source.read_bytes() == before
