"""Check final scan placement and encoded images before exposing a copy."""

import pymupdf as pdf

from . import stream_check
from .engine import guard
from .history import reindex
from .page_crop import _geometry

m = pdf.mupdf
_VERIFY = "Straightened scan verification failed. No copy was published."


def _images(node, saved, buffer, checked, cancel):
    original = m.pdf_dict_gets_inheritable(node, "Resources")
    written = m.pdf_dict_gets_inheritable(saved, "Resources")
    for name in ("XObject", "ColorSpace"):
        stream_check.check_tree(
            m.pdf_dict_gets(original, name), m.pdf_dict_gets(written, name), buffer, checked, cancel
        )


def verify(doc, staged, past, cancel):
    """Follow surviving edits through duplicates, moves, reversals and deletions."""
    guard(cancel)
    scans = {}
    for op in past:
        if op["kind"] == "deskew":
            scans[op["page"]] = True
        else:
            scans = reindex(scans, op)
    if not scans:
        return
    buffer = bytearray(256 * 1024)
    programs, images = set(), set()
    try:
        with stream_check.stream_document(staged, next(iter(scans))) as probe:
            original = pdf._as_pdf_document(doc)
            written = pdf._as_pdf_document(probe)
            for i in scans:
                guard(cancel)
                node = m.pdf_lookup_page_obj(original, i)
                native = m.pdf_lookup_page_obj(written, i)
                saved = native if probe is staged else staged[i]
                if _geometry(node) != _geometry(saved):
                    raise ValueError(_VERIFY)
                stream_check.content(node, native, saved, buffer, programs, cancel)
                _images(node, native, buffer, images, cancel)
            if probe.is_repaired:
                raise ValueError(_VERIFY)
    except (
        ValueError,
        AttributeError,
        ArithmeticError,
        LookupError,
        TypeError,
        m.FzErrorBase,
    ) as exc:
        raise ValueError(_VERIFY) from exc
    guard(cancel)
