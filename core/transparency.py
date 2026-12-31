"""Declare the minimum PDF version for alpha and blend settings."""

import pymupdf as pdf


def ensure_transparency(doc):
    if pdf.mupdf.pdf_version(pdf._as_pdf_document(doc)) < 14:
        # The fill alpha graphics state requires PDF 1.4.
        if doc.xref_get_key(doc.pdf_catalog(), "Version")[1] in (
            "null",
            "/1.0",
            "/1.1",
            "/1.2",
            "/1.3",
        ):
            doc.xref_set_key(doc.pdf_catalog(), "Version", "/1.4")
