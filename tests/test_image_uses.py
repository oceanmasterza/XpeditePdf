"""A direct image can also paint a different OCR sheet through indirect resources."""

import re
from contextlib import closing
from copy import deepcopy
from threading import Event

import pypdfium2 as pdfium
import pytest
from PIL import Image

from core.engine import Session

USES = ("aliases", "nested", "pattern", "image_mask", "soft_group")
ERROR = r"(?i)image|OCR|mask|label"
BLUE = (20, 64, 210)
INK = b"q 96 0 0 96 0 0 cm /Ink Do Q"
IMAGE = (
    b"/Type /XObject /Subtype /Image /Width 16 /Height 16 "
    b"/ColorSpace /DeviceRGB /BitsPerComponent 8"
)
FORM = b"/Type /XObject /Subtype /Form /BBox [0 0 96 96] /Resources "
DIRECT = b"<< /XObject << /Ink 3 0 R >> >>"


def _stream(fields, data):
    return b"<< " + fields + b" /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"


def _source(kind, invisible):
    # Write the names and aliases explicitly. Preserve distinct Form dictionaries
    # and use exactly the same image xref for the direct and indirect routes.
    image = _stream(IMAGE, bytes((190, 40, 37)) * 256)
    if kind in ("aliases", "nested"):
        extra = [_stream(FORM + b"<< >>", b"q Q"), _stream(FORM + DIRECT, INK)]
        if kind == "nested":
            extra.append(_stream(FORM + b"<< /XObject << /Inner 10 0 R >> >>", b"/Inner Do"))
        resources = b"/XObject << /A 9 0 R /B 9 0 R /C %d 0 R >>" % (8 + len(extra))
        paint = b"q /A Do /B Do /C Do Q"
    elif kind == "pattern":
        pattern = (
            b"/Type /Pattern /PatternType 1 /PaintType 1 /TilingType 1 "
            b"/BBox [0 0 96 96] /XStep 96 /YStep 96 /Resources "
        )
        extra = [_stream(pattern + DIRECT, INK)]
        resources = b"/Pattern << /Tile 9 0 R >>"
        paint = b"q /Pattern cs /Tile scn 0 0 96 96 re f Q"
    else:
        image = _stream(IMAGE.replace(b"DeviceRGB", b"DeviceGray"), bytes([61]) * 256)
        if kind == "image_mask":
            extra = [_stream(IMAGE + b" /SMask 3 0 R", bytes((33, 195, 81)) * 256)]
            resources = b"/XObject << /Ink 9 0 R >>"
            paint = INK
        else:
            assert kind == "soft_group"
            group = FORM + DIRECT + b" /Group << /S /Transparency /CS /DeviceGray >>"
            extra = [_stream(group, INK)]
            resources = b"/ExtGState << /GS << /SMask << /S /Luminosity /G 9 0 R >> >> >>"
            paint = b"q /GS gs 0 0 1 rg 0 0 96 96 re f Q"

    text = b"BT /F 12 Tf %d Tr 5 39 Td (Scan 315) Tj ET" % (3 if invisible else 0)
    drawing = paint + b"\n" + text if invisible else text + b"\n" + paint
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 2 /Kids [7 0 R 8 0 R] /MediaBox [0 0 192 96] >>",
        image,
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        _stream(b"", INK),
        _stream(b"", drawing),
        b"<< /Type /Page /Parent 2 0 R /Resources " + DIRECT + b" /Contents 5 0 R >>",
        b"<< /Type /Page /Parent 2 0 R /Resources << "
        + resources
        + b" /Font << /F 4 0 R >> >> /Contents 6 0 R >>",
        *extra,
    ]
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    rows = [b"0000000000 65535 f \n"]
    for n, obj in enumerate(objects, 1):
        rows.append(b"%010d 00000 n \n" % len(out))
        out.extend(b"%d 0 obj\n%s\nendobj\n" % (n, obj))
    at = len(out)
    out.extend(b"xref\n0 %d\n" % len(rows) + b"".join(rows))
    out.extend(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(rows), at))
    return bytes(out)


def _render(path, number):
    with (
        closing(pdfium.PdfDocument(path)) as doc,
        closing(doc[number]) as page,
        closing(page.render(scale=1)) as bitmap,
        closing(bitmap.to_pil()) as image,
        closing(image.convert("RGB")) as rgb,
        closing(page.get_textpage()) as text,
    ):
        return rgb.tobytes(), rgb.getpixel((40, 40)), text.get_text_range()


def _edit(session, kind, **options):
    return session.edit(kind, 0, Event(), lambda *_: None, **options)


@pytest.fixture
def blue(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "blue.png"
    Image.new("RGB", (16, 16), BLUE).save(path)
    return path


@pytest.mark.parametrize("kind", USES)
@pytest.mark.parametrize("invisible", [True, False], ids=["invisible", "underneath"])
@pytest.mark.parametrize("single", [False, True], ids=["all", "one"])
def test_ocr_on_second_sheet_survives_image_edit(tmp_path, blue, kind, invisible, single):
    source = tmp_path / "shared.pdf"
    original = _source(kind, invisible)
    source.write_bytes(original)
    expected = _render(source, 1)
    assert "Scan 315" in expected[2] and expected[1] != (255, 255, 255)
    with closing(Session(source)) as session:
        _edit(session, "rotate", angle=90)
        _edit(session, "rotate", angle=180)
        _edit(session, "undo")
        assert session.past and session.future and session.doc[1].search_for("Scan 315")
        state = session.state(), deepcopy(session.past), deepcopy(session.future)
        (journal,) = tmp_path.rglob("*.dpapi")
        checkpoint = journal.read_bytes()
        pixels = [p.get_pixmap().samples for p in session.doc]
        options = dict(xref=3, path=str(blue))
        if single:
            options["occurrence"] = 0
        try:
            _edit(session, "image", **options)
        except ValueError as exc:
            assert re.search(ERROR, str(exc)), exc
            assert state == (session.state(), session.past, session.future)
            assert checkpoint == journal.read_bytes()
            assert pixels == [p.get_pixmap().samples for p in session.doc]
            _edit(session, "redo")
            assert session.doc[0].rotation == 270
            session.journal.clear()
        else:
            assert single, "Global replacement accepted a shared image on an OCR sheet"
            output = tmp_path / "isolated.pdf"
            session.save(output, Event())
            assert _render(output, 0)[1] == BLUE
            assert _render(output, 1) == expected
        assert session.doc[1].search_for("Scan 315")
    assert source.read_bytes() == original


@pytest.mark.parametrize("kind", USES)
def test_unsafe_old_global_recovery_refused_and_journal_preserved(tmp_path, blue, kind):
    source = tmp_path / "shared.pdf"
    original = _source(kind, True)
    source.write_bytes(original)
    with closing(Session(source)) as previous:
        # Emulate an old accepted edit using the real protected journal.
        previous.journal.write([dict(kind="image", page=0, xref=3, image=blue.read_bytes())])
    (journal,) = tmp_path.rglob("*.dpapi")
    checkpoint = journal.read_bytes()
    with closing(Session(source)) as session:
        (entry,) = session.journal.scan()
        before = session.state()
        with pytest.raises(ValueError, match=ERROR):
            session.recover(entry["id"], Event())
        assert session.state() == before and not session.past and not session.future
        assert session.doc[1].search_for("Scan 315")
        assert journal.read_bytes() == checkpoint
    assert source.read_bytes() == original
