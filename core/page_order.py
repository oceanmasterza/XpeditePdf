"""Match page positions and directly listed content references across Save Copy.

Garbage collection level 1 keeps object numbers. Read the leaf dictionary's
references without loading a stream or traversing indirect arrays. A direct
array contributes its sequence of stream references. Payload and rendering
equivalence need separate checks.
"""

from hashlib import sha256
from struct import Struct

import pymupdf as pdf

from .engine import guard

m = pdf.mupdf
_PAIR = Struct("<IH")
_ERROR = "Could not verify the saved page order."


def _reference(number, generation):
    if not 0 < number < 2**31 or not 0 <= generation <= 65535:
        raise ValueError(_ERROR)
    return _PAIR.pack(number, generation)


def _native(doc, cancel):
    native = pdf._as_pdf_document(doc)
    for index in range(len(doc)):
        if not index % 128:
            guard(cancel)
        page = m.ll_pdf_lookup_page_obj(native.m_internal, index)
        yield _reference(m.ll_pdf_to_num(page), m.ll_pdf_to_gen(page))
        item = m.ll_pdf_dict_gets(page, "Contents")
        if item is not None:
            if number := m.ll_pdf_to_num(item):
                yield _reference(number, m.ll_pdf_to_gen(item))
            elif m.ll_pdf_is_array(item):
                for n in range(m.ll_pdf_array_len(item)):
                    if n and not n % 256:
                        guard(cancel)
                    ref = m.ll_pdf_array_get(item, n)
                    yield _reference(m.ll_pdf_to_num(ref), m.ll_pdf_to_gen(ref))
            elif not m.ll_pdf_is_null(item):
                raise ValueError(_ERROR)
        yield _END_PAGE
    if doc.is_repaired:
        raise ValueError(_ERROR)


def _large(pages, cancel):
    from pypdf.generic import ArrayObject, IndirectObject, NullObject

    for index in range(len(pages)):
        if not index % 128:
            guard(cancel)
        page = pages[index]
        ref = page.indirect_reference
        if not isinstance(ref, IndirectObject):
            raise ValueError(_ERROR)
        yield _reference(ref.idnum, ref.generation)
        if "/Contents" in page:
            item = page.raw_get("/Contents")
            if isinstance(item, IndirectObject):
                yield _reference(item.idnum, item.generation)
            elif isinstance(item, ArrayObject):
                for n, ref in enumerate(item):
                    if n and not n % 256:
                        guard(cancel)
                    if not isinstance(ref, IndirectObject):
                        raise ValueError(_ERROR)
                    yield _reference(ref.idnum, ref.generation)
            elif not isinstance(item, NullObject):
                raise ValueError(_ERROR)
        yield _END_PAGE


# No valid leaf or stream has object number zero.
_END_PAGE = _PAIR.pack(0, 0)


def fingerprint(doc, cancel):
    guard(cancel)
    digest = sha256()
    records = _native if isinstance(doc, pdf.Document) else _large
    for item in records(doc, cancel):
        digest.update(item)
    guard(cancel)
    return digest.digest()
