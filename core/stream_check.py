"""Bounded raw-stream and decoding checks shared by page edits and page review."""

from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
from itertools import zip_longest

import pymupdf as pdf

from .engine import _Document, guard

m = pdf.mupdf
_VERIFY = "Could not verify the saved PDF streams."


def _get(node, key):
    obj = m.pdf_dict_gets(node, key)
    return obj if obj.m_internal else None


@contextmanager
def stream_document(staged, index):
    """Keep one raw-stream reader. pypdf would cache entire /Contents objects."""
    if isinstance(staged, pdf.Document):
        yield staged
        return
    file = staged[index].indirect_reference.pdf.stream
    if isinstance(file, BytesIO):
        # Small, already in-memory references. Never use MuPDF's memory cursor
        # for large files, even if a caller has put one in a BytesIO.
        position = file.tell()
        size = file.seek(0, 2)
        file.seek(position)
        if size >= 1 << 31:
            raise ValueError(_VERIFY)
        with file.getbuffer() as view, _Document(stream=view, filetype="pdf") as probe:
            yield probe
            if probe.is_repaired:
                raise ValueError(_VERIFY)
    else:
        # The protected large-file writer passes its still-locked handle to
        # pypdf. The verified adapter reads it through an independent cursor.
        from .stage import reopen

        with reopen(file) as probe:
            yield probe


def raw(ref, buffer, cancel):
    """Stream the encoded bytes only, including unsaved edits resident in MuPDF."""
    length = _get(ref, "Length")
    if not m.pdf_is_stream(ref) or length is None or not m.pdf_is_int(length):
        raise ValueError(_VERIFY)
    size = m.pdf_to_int64(length)
    digest = sha256()
    # New objects need no file offset. MuPDF 1.28.2's open_raw_stream
    # requires one, whereas load_raw_stream retains an existing stream buffer.
    entry = m.ll_pdf_get_xref_entry_no_change(
        m.ll_pdf_get_bound_document(ref.m_internal), m.pdf_to_num(ref)
    )
    if entry and entry.stm_buf:
        stream = m.fz_open_buffer(m.pdf_load_raw_stream(ref))
    else:
        stream = m.pdf_open_raw_stream(ref)
    consumed = 0
    with memoryview(buffer) as view:
        while True:
            guard(cancel)
            n = stream.fz_read(m.python_buffer_data(buffer), len(buffer))
            if not n:
                break
            consumed += n
            digest.update(view[:n])
    if stream.m_internal.error or consumed != size:
        raise ValueError(_VERIFY)
    return size, digest.digest()


def refs(value):
    if value is None:
        return
    if m.pdf_is_array(value):
        for i in range(m.pdf_array_len(value)):
            yield m.pdf_array_get(value, i)
    else:
        yield value


def content(node, saved, page, buffer, checked, cancel):
    original, written = _get(node, "Contents"), _get(saved, "Contents")
    if (original is None) != (written is None):
        raise ValueError(_VERIFY)
    if written is None:
        return
    if not isinstance(page, m.PdfObj):
        # Check pypdf's independent references without fetching any stream.
        contents = page.raw_get("/Contents")
        if isinstance(contents, list):
            if not m.pdf_is_array(written) or len(contents) != m.pdf_array_len(written):
                raise ValueError(_VERIFY)
            for i, item in enumerate(contents):
                guard(cancel)
                ref = m.pdf_array_get(written, i)
                if (item.idnum, item.generation) != (m.pdf_to_num(ref), m.pdf_to_gen(ref)):
                    raise ValueError(_VERIFY)
        elif (contents.idnum, contents.generation) != (
            m.pdf_to_num(written),
            m.pdf_to_gen(written),
        ):
            raise ValueError(_VERIFY)
    for a, b in zip_longest(refs(original), refs(written)):
        guard(cancel)
        if a is None or b is None:
            raise ValueError(_VERIFY)
        key = m.pdf_to_num(a), m.pdf_to_gen(a)
        if not key[0] or key != (m.pdf_to_num(b), m.pdf_to_gen(b)):
            raise ValueError(_VERIFY)
        if key not in checked:
            # Equal encoded bytes can paint differently under another filter.
            for name in ("Filter", "DecodeParms"):
                check_tree(
                    m.pdf_dict_gets(a, name), m.pdf_dict_gets(b, name), buffer, set(), cancel
                )
            if raw(a, buffer, cancel) != raw(b, buffer, cancel):
                raise ValueError(_VERIFY)
            if len(checked) >= 4096:
                checked.clear()
            checked.add(key)


def budget_tree(original, checked, cancel):
    """Reject a resource tree we cannot later compare. Do not read payloads."""
    _walk(original, original, None, checked, cancel, preflight=True)


def check_tree(original, written, buffer, checked, cancel):
    _walk(original, written, buffer, checked, cancel, preflight=False)


def _walk(original, written, buffer, checked, cancel, *, preflight):
    # Equal resource names and xrefs alone do not establish equal pixels.
    # Follow DecodeParms and ICCBased profiles as well as the image stream.
    remaining = 4096

    def compare(a, b, depth=0):
        nonlocal remaining
        remaining -= 1
        if remaining < 0 or depth > 24:
            raise ValueError(_VERIFY)
        guard(cancel)
        ref = m.pdf_to_num(a), m.pdf_to_gen(a)
        if ref != (m.pdf_to_num(b), m.pdf_to_gen(b)):
            raise ValueError(_VERIFY)
        if ref[0]:
            if ref in checked:
                return
            if len(checked) >= 4096:
                checked.clear()
            checked.add(ref)
            if m.pdf_is_stream(a) != m.pdf_is_stream(b):
                raise ValueError(_VERIFY)
            if (
                not preflight
                and m.pdf_is_stream(a)
                and raw(a, buffer, cancel) != raw(b, buffer, cancel)
            ):
                raise ValueError(_VERIFY)
        if m.pdf_is_dict(a):
            size = m.pdf_dict_len(a)
            if not m.pdf_is_dict(b) or size != m.pdf_dict_len(b) or size > 256:
                raise ValueError(_VERIFY)
            for i in range(size):
                key = m.pdf_dict_get_key(a, i)
                value = m.pdf_dict_get(b, key)
                if not value.m_internal and not any(
                    not m.pdf_objcmp(key, m.pdf_dict_get_key(b, j)) for j in range(size)
                ):
                    raise ValueError(_VERIFY)
                compare(m.pdf_dict_get_val(a, i), value, depth + 1)
        elif m.pdf_is_array(a):
            size = m.pdf_array_len(a)
            if not m.pdf_is_array(b) or size != m.pdf_array_len(b):
                raise ValueError(_VERIFY)
            for i in range(size):
                compare(m.pdf_array_get(a, i), m.pdf_array_get(b, i), depth + 1)
        elif m.pdf_is_int(a):
            # The pinned native comparator truncates integer differences to 32 bits.
            if not m.pdf_is_int(b) or m.pdf_to_int64(a) != m.pdf_to_int64(b):
                raise ValueError(_VERIFY)
        elif m.pdf_is_int(b):
            # Writer shortens an exactly integral real (e.g. 12.0) to an integer.
            # Do not round the saved int64 to a binary32 before comparing it.
            if not m.pdf_is_real(a) or m.pdf_to_real(a) != m.pdf_to_int64(b):
                raise ValueError(_VERIFY)
        elif m.pdf_objcmp_resolve(a, b):
            raise ValueError(_VERIFY)

    compare(original, written)
