"""Stream an editable DOCX to the held export file, then check it before publication."""

from hashlib import sha256
from math import sqrt
from time import monotonic
from xml.etree import ElementTree as xml
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

import pymupdf as pdf

from . import word_parts as parts
from .engine import guard
from .page_objects import view_rotation
from .word_layout import Picture, Table, layout

_MAIN = "word/document.xml"
_RELS = "word/_rels/document.xml.rels"


def _page(items, new_page, pictures, cancel):
    if not items or new_page and isinstance(items[0], Table):
        yield xml.tostring(parts.paragraph(start=new_page), encoding="utf-8")
        new_page = False
    for item in items:
        guard(cancel)
        if isinstance(item, Picture):
            pictures.append(item)
            yield parts.inline(item, len(pictures), new_page)
        elif isinstance(item, Table):
            yield xml.tostring(parts.table(item), encoding="utf-8")
        else:
            yield xml.tostring(parts.paragraph(item, new_page), encoding="utf-8")
        new_page = False


def _preview(doc, item):
    page = doc[item.index]
    box = item.box
    zoom = min(item.density, 3, sqrt(8_000_000 / box.get_area()), 8000 / max(box.width, box.height))
    clip = box * view_rotation(page)
    transform = pdf.Matrix(zoom, zoom).prerotate(-page.rotation)
    try:
        pix = page.get_pixmap(matrix=transform, clip=clip, annots=False)
        if min(pix.width, pix.height) < 1:
            raise ValueError("Cannot render an image for this page.")
        return pix.tobytes("png")
    finally:
        # Rendering image sheets may leave decoded tiles in the native store.
        pdf.TOOLS.store_shrink(100)


def _write(doc, archive, indices, cancel, progress):
    pictures = []
    any_text = False
    digest = sha256()
    next_update = 0.0
    for name, data in parts.parts():
        # Suppress system time and user-specific file information in ZIP headers.
        archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
    # ZIP supports one open output member at a time. Remember lightweight
    # placements only and render each figure when its own member is open.
    with archive.open(_MAIN, "w") as body:

        def emit(chunk):
            body.write(chunk)
            digest.update(chunk)

        emit(parts.PREFIX.encode())
        for count, index in enumerate(indices, 1):
            guard(cancel)
            try:
                items, text = layout(doc[index], cancel)
                any_text |= text
                for chunk in _page(items, count > 1, pictures, cancel):
                    emit(chunk)
            except ValueError as exc:
                raise ValueError(f"Page {index + 1}. {exc}") from exc
            if count in (1, len(indices)) or monotonic() >= next_update:
                progress(count, len(indices) * 2)
                next_update = monotonic() + 0.08
            if any(isinstance(item, Picture) for item in items):
                pdf.TOOLS.store_shrink(100)
        if not any_text:
            raise ValueError(
                "No editable text found in this range. Choose pages with visible text."
            )
        emit(parts.SUFFIX.encode())
    with archive.open(_RELS, "w") as rels:
        rels.write(f'<Relationships xmlns="{parts.REL}">'.encode())
        for name in ("styles", "numbering"):
            rels.write(parts.link(name, name, name + ".xml").encode())
        for n in range(1, len(pictures) + 1):
            guard(cancel)
            rels.write(parts.link(f"pic{n}", "image", f"media/{n}.png").encode())
        rels.write(b"</Relationships>")
    for n, item in enumerate(pictures, 1):
        guard(cancel)
        data = _preview(doc, item)
        guard(cancel)
        archive.writestr(ZipInfo(f"word/media/{n}.png"), data, compress_type=ZIP_STORED)
        if n < len(pictures) and (n == 1 or monotonic() >= next_update):
            progress(len(indices) + n * len(indices) // len(pictures), len(indices) * 2)
            next_update = monotonic() + 0.08
        del data
        if archive.fp.tell() > 512 * 1024**2:
            raise ValueError("Word may not open a document over 512 MB. Choose a shorter range.")
    return len(pictures), digest.digest()


def _verify(stream, count, digest, cancel):
    """Read through each member's CRC without retaining the document tree."""
    stream.flush()
    stream.seek(0)
    with ZipFile(stream, "r") as archive:
        expected = {_MAIN, _RELS, *(name for name, _ in parts.parts())}
        expected.update(f"word/media/{n}.png" for n in range(1, count + 1))
        names = archive.namelist()
        if len(names) != len(expected) or set(names) != expected:
            raise ValueError("Incomplete Word document.")
        actual = sha256()
        for name in names:
            guard(cancel)
            with archive.open(name) as src:
                while data := src.read(256 * 1024):
                    guard(cancel)
                    if name == _MAIN:
                        actual.update(data)
        if actual.digest() != digest:
            raise ValueError("Word document verification failed.")


def write_docx(doc, stream, first, last, cancel, progress):
    """Indices are zero-based and last is exclusive. Never close or reopen the path."""
    guard(cancel)
    with ZipFile(stream, "w", ZIP_DEFLATED, allowZip64=False) as archive:
        count, digest = _write(doc, archive, range(first, last), cancel, progress)
    guard(cancel)
    progress(2 * (last - first), 2 * (last - first))
    guard(cancel)
    _verify(stream, count, digest, cancel)
    guard(cancel)
