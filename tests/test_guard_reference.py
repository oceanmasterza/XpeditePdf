"""Compare the protected stream writer and forced path fallback on the same source."""

import hashlib
import random
import re
from contextlib import closing
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader
from pypdf.generic import read_object

from core import storage
from core.engine import Session

PERMANENT = b"fixed-doc-id-001"
PREVIOUS = b"old-revision-002"
INFO = {"/Title": "Survey & résumé", "/Author": "QA", "/Subject": "A (small) map"}
# A reproducible binary attachment crosses the native writer's 128 KiB buffer.
FILES = {
    "samples.bin": random.Random(73).randbytes(128 * 1024 + 1),
    "notes.txt": "Café\n42 m\n".encode(),
}


def make_source(path, version, with_id):
    with pdf.open() as doc:
        for i in range(3):
            page = doc.new_page(width=360, height=240)
            page.insert_text((32, 56), f"Entry {i + 1}", fontsize=18)
            page.draw_rect((34, 80, 120 + i * 40, 128), fill=(0.1, 0.6, 0.7))
        note = page.add_rect_annot((28, 74, 208, 136))
        note.set_info(content="Keep this note", title="Surveyor")
        note.update()
        doc.xref_set_key(note.xref, "NM", "(original-square)")
        page.set_rotation(270)
        doc.set_metadata({key[1:].lower(): value for key, value in INFO.items()})
        for name, data in FILES.items():
            doc.embfile_add(name, data)
        if with_id:
            doc.xref_set_key(-1, "ID", f"[<{PERMANENT.hex()}><{PREVIOUS.hex()}>]")
        raw = doc.tobytes(no_new_id=True, deflate=True)
    # Both versions support these objects. A same-length header keeps xref offsets intact.
    assert raw.startswith(b"%PDF-1.")
    path.write_bytes(version.encode("ascii") + raw[8:])


def save(source, target):
    with closing(Session(source)) as session:
        cancel = Event()
        (box,) = session.doc[0].search_for("Entry")
        session.edit("highlight", 0, cancel, lambda *_: None, rects=[list(box)])
        session.edit("rotate", 1, cancel, lambda *_: None, angle=90)
        result = session.save(target, cancel)
        assert not result["dirty"] and "warning" not in result


def ids(array):
    return tuple(bytes(value.original_bytes) for value in array)


def inspect_pdf(path, version, with_id, *, edited):
    with path.open("rb") as stream:
        doc = PdfReader(stream, strict=True)
        assert not doc.is_encrypted and doc.pdf_header == version
        assert doc.root_object.get("/Version") is None
        assert dict(doc.metadata) == INFO
        assert {name: doc.attachments[name] for name in doc.attachments} == {
            name: [data] for name, data in FILES.items()
        }
        identity = ids(doc.trailer.get("/ID", ()))
        if not edited:
            assert identity == ((PERMANENT, PREVIOUS) if with_id else ())
        else:
            assert len(identity) == 2 and all(len(value) == 16 for value in identity)
            if with_id:
                assert identity[0] == PERMANENT and identity[1] != PREVIOUS
        assert len(doc.pages) == 3
        for i, page in enumerate(doc.pages):
            assert list(page.mediabox) == [0, 0, 360, 240]
            assert page.rotation == (0, 90 if edited else 0, 270)[i]
            assert page.extract_text().strip() == f"Entry {i + 1}"
            annots = [a.get_object() for a in page.get("/Annots", [])]
            if i == 2:
                (square,) = annots
                assert square["/Subtype"] == "/Square"
                assert square["/Contents"] == "Keep this note"
                assert square["/T"] == "Surveyor" and square["/NM"] == "original-square"
            elif edited and i == 0:
                (highlight,) = annots
                assert highlight["/Subtype"] == "/Highlight"
                assert len(highlight["/QuadPoints"]) == 8 and "/N" in highlight["/AP"]
            else:
                assert not annots
        return identity


def pixels(doc, i, annotations, rotation=0):
    with closing(doc[i]) as page:
        with closing(page.render(rotation=rotation, draw_annots=annotations)) as bitmap:
            rgb = bitmap.to_pil().convert("RGB")
            return rgb.size, hashlib.sha256(rgb.tobytes()).digest()


def normalized(path, expected_ids):
    """Every byte except the parsed ID array must match, including attachment streams."""
    data = path.read_bytes()
    (marker,) = re.finditer(rb"/ID\s*(?=\[)", data)
    with BytesIO(data) as stream:
        stream.seek(marker.end())
        assert ids(read_object(stream, None)) == expected_ids
        return data[: marker.end()] + data[stream.tell() :]


@pytest.mark.parametrize("version, with_id", [("%PDF-1.6", False), ("%PDF-1.7", True)])
def test_protected_save_matches_path_writer(tmp_path, monkeypatch, version, with_id):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    if not storage._protected_staging(tmp_path):
        pytest.skip("Requires protected staging on a local NTFS volume")
    source = tmp_path / "survey – original.pdf"
    protected = tmp_path / "stream.pdf"
    fallback = tmp_path / "path.pdf"
    make_source(source, version, with_id)
    original = source.read_bytes()
    inspect_pdf(source, version, with_id, edited=False)
    save(source, protected)
    with monkeypatch.context() as patch:
        patch.setattr(storage, "_protected_staging", lambda _: False)
        save(source, fallback)
    assert source.read_bytes() == original
    assert not list(tmp_path.glob(".pdf-work-*"))
    a = inspect_pdf(protected, version, with_id, edited=True)
    b = inspect_pdf(fallback, version, with_id, edited=True)
    with (
        pdfium.PdfDocument(source) as old,
        pdfium.PdfDocument(protected) as guarded,
        pdfium.PdfDocument(fallback) as legacy,
    ):
        for i in range(3):
            base = pixels(old, i, False, rotation=90 if i == 1 else 0)
            assert base == pixels(guarded, i, False) == pixels(legacy, i, False)
            marked = pixels(guarded, i, True)
            assert marked == pixels(legacy, i, True)
            if i == 0:
                assert marked != base
            elif i == 2:
                assert marked != base and marked == pixels(old, i, True)
            else:
                assert marked == base
    assert normalized(protected, a) == normalized(fallback, b)
