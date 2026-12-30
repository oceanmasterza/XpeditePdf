"""Verify every numbered sheet against the working copy before publication.

Static numbering is applied after page edits. Only annotations and disjoint
numbering ranges can follow. Page positions and resources stay fixed.
"""

import pymupdf as pdf

from . import stream_check
from .engine import guard
from .page_crop import _geometry

m = pdf.mupdf
_ERROR = "Could not verify the page numbers. No copy was saved."


def preflight(doc, op, cancel):
    """Check resource budgets on the disposable document before journalling."""
    checked = set()
    native = pdf._as_pdf_document(doc)
    for index in range(op["first"], op["last"]):
        guard(cancel)
        page = m.pdf_lookup_page_obj(native, index)
        try:
            stream_check.budget_tree(m.pdf_dict_gets(page, "Resources"), checked, cancel)
        except (ValueError, m.FzErrorBase) as exc:
            raise ValueError(
                f"Page {index + 1}. The resources are too complex to verify after numbering."
            ) from exc


def verify(doc, staged, past, cancel):
    """Check geometry, ordered content programs, font mappings and resources."""
    ranges = sorted((op["first"], op["last"]) for op in past if op["kind"] == "number_pages")
    if not ranges:
        return
    guard(cancel)
    buffer = bytearray(256 * 1024)
    programs, resources = set(), set()
    try:
        with stream_check.stream_document(staged, ranges[0][0]) as probe:
            original, written = pdf._as_pdf_document(doc), pdf._as_pdf_document(probe)
            for start, end in ranges:
                for index in range(start, end):
                    guard(cancel)
                    source = m.pdf_lookup_page_obj(original, index)
                    target = m.pdf_lookup_page_obj(written, index)
                    independent = target if probe is staged else staged[index]
                    if (
                        m.pdf_to_num(source) != m.pdf_to_num(target)
                        or m.pdf_to_gen(source) != m.pdf_to_gen(target)
                        or _geometry(source) != _geometry(independent)
                    ):
                        raise ValueError(_ERROR)
                    stream_check.content(source, target, independent, buffer, programs, cancel)
                    # Check the resource graph including existing fonts, XObjects
                    # and the new Helvetica reference. Reject over-budget trees.
                    stream_check.check_tree(
                        m.pdf_dict_gets(source, "Resources"),
                        m.pdf_dict_gets(target, "Resources"),
                        buffer,
                        resources,
                        cancel,
                    )
            if probe.is_repaired:
                raise ValueError(_ERROR)
    except (
        ValueError,
        ArithmeticError,
        LookupError,
        AttributeError,
        TypeError,
        m.FzErrorBase,
    ) as exc:
        raise ValueError(_ERROR) from exc
    guard(cancel)
