"""Small, byte-exact coverage of image routing and shared cache eviction."""

import os
from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core import retained, storage
from core.engine import Session
from core.export import execute
from core.retained import use_selection

RED, BLUE = (192, 23, 91), (19, 94, 175)
SIDE = 48
LENGTH = SIDE * SIDE * 3
PAINT = b"q 48 0 0 48 0 0 cm /Ink Do Q"
IMAGE = b"/Type /XObject /Subtype /Image /Width 48 /Height 48 /ColorSpace /DeviceRGB /BitsPerComponent 8"


def _stream(fields, data, *, indirect=False):
    length = b"4 0 R" if indirect else str(len(data)).encode()
    return b"<< " + fields + b" /Length " + length + b" >>\nstream\n" + data + b"\nendstream"


def _fixture(kind, *, pages=1, override=None):
    # Preserve the indirect length and the two names for the same form.
    # Re-serializing through a library can silently canonicalize both cases.
    data = bytes(RED) * (SIDE * SIDE)
    if kind == "mask":
        data = bytes(LENGTH // 4) + data[LENGTH // 4 :]
    fields = IMAGE + (b" /Mask 4 0 R" if kind == "mask" else b"")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"",  # /Pages, once all leaf numbers are known
        _stream(fields, data, indirect=kind == "indirect"),
        b"[0 0 0 0 0 0]" if kind == "mask" else str(LENGTH).encode(),
    ]
    drawing = PAINT
    if kind == "forms":
        form = b"/Type /XObject /Subtype /Form /BBox [0 0 48 48] /Resources "
        objects.append(_stream(form + b"<< >>", b"q Q"))
        objects.append(_stream(form + b"<< /XObject << /Ink 3 0 R >> >>", PAINT))
        resources = b"<< /XObject << /A 5 0 R /B 5 0 R /C 6 0 R >> >>"
        drawing = b"q /A Do /B Do /C Do Q"
    elif kind == "pattern":
        pattern = (
            b"/Type /Pattern /PatternType 1 /PaintType 1 /TilingType 1 "
            b"/BBox [0 0 48 48] /XStep 48 /YStep 48 /Resources << /XObject << /Ink 3 0 R >> >>"
        )
        objects.append(_stream(pattern, PAINT))
        resources = b"<< /Pattern << /Tile 5 0 R >> >>"
        drawing = b"q /Pattern cs /Tile scn 0 0 48 48 re f Q"
    else:
        resources = b"<< /XObject << /Ink 3 0 R /Duplicate 3 0 R >> >>"
        if kind == "shared":
            objects.append(resources)
            resources = b"5 0 R"

    alternate = b""
    if override is not None:
        objects.append(_stream(IMAGE, bytes(BLUE) * (SIDE * SIDE)))
        alternate = b" /Resources << /XObject << /Ink %d 0 R >> >>" % len(objects)
    objects.append(_stream(b"", drawing))
    content = len(objects)
    kids = []
    for i in range(pages):
        kids.append(b"%d 0 R" % (len(objects) + 1))
        extra = alternate if i == override else b""
        objects.append(b"<< /Type /Page /Parent 2 0 R /Contents %d 0 R%s >>" % (content, extra))
    objects[1] = b"<< /Type /Pages /Count %d /Kids [%s] /MediaBox [0 0 48 48] /Resources %s >>" % (
        pages,
        b" ".join(kids),
        resources,
    )
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    rows = [b"0000000000 65535 f \n"]
    for number, obj in enumerate(objects, 1):
        rows.append(b"%010d 00000 n \n" % len(out))
        out.extend(b"%d 0 obj\n%s\nendobj\n" % (number, obj))
    at = len(out)
    out.extend(b"xref\n0 %d\n" % len(rows) + b"".join(rows))
    out.extend(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(rows), at))
    return bytes(out), drawing


def _check_copy(path, drawing, colors, *, mask=False):
    with path.open("rb") as stream, closing(PdfReader(stream, strict=True)) as reader:
        assert len(reader.pages) == len(colors)
        assert all(page["/Contents"].get_data() == drawing for page in reader.pages)
        if mask:
            image = reader.pages[0]["/Resources"]["/XObject"]["/Ink"]
            assert list(image["/Mask"]) == [0] * 6
    with closing(pdfium.PdfDocument(path)) as doc:
        assert len(doc) == len(colors)
        for i, color in enumerate(colors):
            with (
                closing(doc[i]) as page,
                closing(page.render(scale=1, fill_color=(255, 255, 255, 255))) as bitmap,
                closing(bitmap.to_pil()) as image,
                closing(image.convert("RGB")) as rgb,
            ):
                assert rgb.getpixel((24, 24)) == color
                if mask:
                    assert rgb.getpixel((24, 4)) == (255, 255, 255)


def _export(session, dest):
    count = len(session.doc)
    result = execute(
        "export", session, Event(), lambda *_: None, fmt="pdf", path=dest, first=0, last=count
    )
    assert result["pages"] == count
    assert not session.doc.is_dirty and not session.doc.is_repaired


@pytest.mark.parametrize("kind", ["indirect", "forms", "pattern", "mask"])
def test_single_unique_image_routes_at_exact_payload(tmp_path, monkeypatch, kind):
    source, dest = tmp_path / "source.pdf", tmp_path / "range.pdf"
    original, drawing = _fixture(kind)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        monkeypatch.setattr(retained, "IMAGE_THRESHOLD", LENGTH + 1)
        assert not use_selection(session, 0, 1, Event())
        monkeypatch.setattr(retained, "IMAGE_THRESHOLD", LENGTH)
        assert use_selection(session, 0, 1, Event())
        _export(session, dest)
    _check_copy(dest, drawing, [RED], mask=kind == "mask")
    assert source.read_bytes() == original


@pytest.mark.parametrize("kind", ["shared", "direct"])
def test_one_leaf_override_is_counted_only_in_its_range(tmp_path, monkeypatch, kind):
    monkeypatch.setattr(retained, "IMAGE_THRESHOLD", LENGTH + 1)
    source, dest = tmp_path / "source.pdf", tmp_path / "range.pdf"
    original, drawing = _fixture(kind, pages=7, override=3)
    source.write_bytes(original)
    with closing(Session(source)) as session:
        for first, last in ((0, 3), (3, 4), (4, 7)):
            assert not use_selection(session, first, last, Event())
        assert use_selection(session, 0, 7, Event())
        _export(session, dest)
    _check_copy(dest, drawing, [RED] * 3 + [BLUE] + [RED] * 3)
    assert source.read_bytes() == original


@pytest.mark.skipif(os.name != "nt", reason="The file-backed export uses Windows staging")
def test_shared_image_not_evicted_after_every_signature(tmp_path, monkeypatch):
    if not storage._protected_staging(tmp_path):
        pytest.skip("The retained route needs fixed NTFS")
    monkeypatch.setattr(retained, "IMAGE_THRESHOLD", LENGTH)
    source, dest = tmp_path / "source.pdf", tmp_path / "range.pdf"
    original, drawing = _fixture("shared", pages=12)
    source.write_bytes(original)
    evictions = []
    purge = pdf.mupdf.pdf_purge_object_from_store
    empty = pdf.mupdf.pdf_empty_store

    def purge_one(doc, ref):
        evictions.append(ref)
        return purge(doc, ref)

    def empty_all(doc):
        evictions.append(None)
        return empty(doc)

    with closing(Session(source)) as session:
        assert use_selection(session, 0, 12, Event())
        with monkeypatch.context() as monitor:
            monitor.setattr(pdf.mupdf, "pdf_purge_object_from_store", purge_one)
            monitor.setattr(pdf.mupdf, "pdf_empty_store", empty_all)
            _export(session, dest)
    # Release once for the source and once for the staged document when the last
    # sheet is done. Releasing per sheet would cause 24 evictions.
    assert len(evictions) == 2 and all(evictions)
    _check_copy(dest, drawing, [RED] * 12)
    assert source.read_bytes() == original


def _inherited(path):
    # All ten input objects are reachable. Dropping the cover removes 3 + 4,
    # so MuPDF's compact writer would have to map red 5 -> 3 and blue 6 -> 4.
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 3 /Kids [4 0 R 9 0 R 10 0 R] /MediaBox [0 0 48 48] "
        b"/Resources << /XObject << /Ink 5 0 R /Blue 6 0 R >> >> >>",
        _stream(b"", b"% COVER-ONLY\nq Q"),
        b"<< /Type /Page /Parent 2 0 R /Contents 3 0 R /Resources << >> >>",
        _stream(IMAGE, bytes(RED) * (SIDE * SIDE)),
        _stream(IMAGE, bytes(BLUE) * (SIDE * SIDE)),
        _stream(b"", PAINT),
        _stream(b"", PAINT.replace(b"Ink", b"Blue")),
        b"<< /Type /Page /Parent 2 0 R /Contents 7 0 R >>",
        b"<< /Type /Page /Parent 2 0 R /Contents 8 0 R >>",
    ]
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    rows = [b"0000000000 65535 f \n"]
    for number, obj in enumerate(objects, 1):
        rows.append(b"%010d 00000 n \n" % len(out))
        out.extend(b"%d 0 obj\n%s\nendobj\n" % (number, obj))
    at = len(out)
    out.extend(b"xref\n0 %d\n" % len(rows) + b"".join(rows))
    out.extend(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(rows), at))
    path.write_bytes(out)


def _colors(path):
    with closing(pdfium.PdfDocument(path)) as doc:
        result = []
        for index in range(len(doc)):
            with (
                closing(doc[index]) as page,
                closing(page.render(scale=1)) as bitmap,
                closing(bitmap.to_pil()) as image,
                closing(image.convert("RGB")) as rgb,
            ):
                result.append(rgb.getpixel((24, 24)))
        return result


def test_shared_direct_resource_survives_partial_range(tmp_path, monkeypatch):
    if not storage._protected_staging(tmp_path):
        pytest.skip("Retained export needs protected staging")
    src, dst = tmp_path / "input.pdf", tmp_path / "range.pdf"
    _inherited(src)
    original = src.read_bytes()
    monkeypatch.setattr(retained, "IMAGE_THRESHOLD", LENGTH)
    assert _colors(src) == [(255, 255, 255), RED, BLUE]
    with closing(Session(src)) as session:
        assert retained.use_selection(session, 1, 3, Event())
        result = execute(
            "export", session, Event(), lambda *_: None, fmt="pdf", path=dst, first=1, last=3
        )
    assert result == {"pages": 2} and src.read_bytes() == original
    assert b"COVER-ONLY" not in dst.read_bytes()
    pixels = _colors(dst)
    assert pixels == [RED, BLUE], pixels
    with dst.open("rb") as stream, closing(PdfReader(stream, strict=True)) as reader:
        assert len(reader.pages) == 2
        first, second = reader.pages
        shared = first.raw_get("/Resources")
        assert shared.idnum == second.raw_get("/Resources").idnum
        for page in reader.pages:
            resources = page["/Resources"]["/XObject"]
            assert resources["/Ink"].get_data() == bytes(RED) * (SIDE * SIDE)
            assert resources["/Blue"].get_data() == bytes(BLUE) * (SIDE * SIDE)


@pytest.mark.parametrize("use_retained", [False, True])
@pytest.mark.parametrize("fault", ["blank", "wrong"])
def test_wrong_picture_fails_even_with_intact_text_and_boxes(
    tmp_path, monkeypatch, fault, use_retained
):
    from core import snapshot

    if not storage._protected_staging(tmp_path):
        pytest.skip("Requires protected staging")
    src, dst = tmp_path / "input.pdf", tmp_path / "output.pdf"
    _inherited(src)
    original = src.read_bytes()
    monkeypatch.setattr(retained, "IMAGE_THRESHOLD", LENGTH if use_retained else len(original) + 1)
    write = snapshot.write

    def damaged(doc, *args, **kwargs):
        (content,) = doc[1].get_contents()
        doc.update_stream(content, b"q Q" if fault == "blank" else PAINT)
        return write(doc, *args, **kwargs)

    monkeypatch.setattr(snapshot, "write", damaged)
    with closing(Session(src)) as session:
        before = session.state()
        with pytest.raises(ValueError, match="Page 3 changed during export"):
            execute(
                "export", session, Event(), lambda *_: None, fmt="pdf", path=dst, first=1, last=3
            )
        assert before == session.state()
    assert not dst.exists() and not list(tmp_path.glob(".pdf-work-*"))
    assert src.read_bytes() == original


@pytest.mark.parametrize("interrupt", [True, False])
def test_visual_tiles_released_on_cancel_and_success(tmp_path, monkeypatch, interrupt):
    from core import split

    if not storage._protected_staging(tmp_path):
        pytest.skip("Requires protected staging")
    src, dst = tmp_path / "input.pdf", tmp_path / "output.pdf"
    _inherited(src)
    monkeypatch.setattr(retained, "IMAGE_THRESHOLD", LENGTH)
    cancel = Event()
    signature = split._signature
    shrink = pdf.TOOLS.store_shrink
    events = []

    def capture(page):
        value = signature(page)
        events.append("page")
        if interrupt:
            cancel.set()
        return value

    def release(percent):
        if percent == 100:
            events.append("release")
        return shrink(percent)

    with closing(Session(src)) as session:
        monkeypatch.setattr(split, "_signature", capture)
        monkeypatch.setattr(pdf.TOOLS, "store_shrink", release)

        def run():
            execute(
                "export", session, cancel, lambda *_: None, fmt="pdf", path=dst, first=1, last=3
            )

        if interrupt:
            with pytest.raises(InterruptedError):
                run()
            assert events == ["page", "release"] and not dst.exists()
        else:
            run()
            assert events == ["page", "page", "release"] * 2
            assert _colors(dst) == [RED, BLUE]
