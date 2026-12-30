"""Inspect the document EmbeddedFiles tree without following filenames or actions."""

from hashlib import sha256
from pathlib import Path
from unicodedata import category

import pymupdf as pdf

from .engine import allows_copy, guard
from .storage import publish_export

m = pdf.mupdf
get = m.pdf_dict_gets
MAX_ITEMS = 10000
MAX_BYTES = 256 * 1024 * 1024
_INVALID = "The PDF attachment index is incomplete or ambiguous."
_LIMIT = "The PDF attachment index is too large to review."
_BAD = "The embedded file could not be verified. No copy was saved."


def _ready(session, cancel, revision):
    guard(cancel)
    session.unchanged()
    if (
        type(revision) is not int
        or session.revision != revision
        or session.reason
        or not allows_copy(session)
    ):
        raise ValueError("Attachment review requires the current unprotected PDF.")


def _label(value):
    if not m.pdf_is_string(value) or m.pdf_to_str_len(value) > 4096:
        raise ValueError(_INVALID)
    text = m.pdf_to_text_string(value)
    if len(text) > 512:
        raise ValueError(_LIMIT)
    return "".join(c if not category(c).startswith("C") else "\ufffd" for c in text)


def _named(root, cancel):
    tree = get(get(root, "Names"), "EmbeddedFiles")
    if not tree.m_internal:
        return
    stack = [tree]
    seen = set()
    nodes = count = 0
    while stack:
        guard(cancel)
        node = stack.pop()
        nodes += 1
        ref = m.pdf_to_num(node)
        if not m.pdf_is_dict(node) or (ref and ref in seen):
            raise ValueError(_INVALID)
        if ref:
            seen.add(ref)
        kids, pairs = get(node, "Kids"), get(node, "Names")
        if kids.m_internal:
            if not m.pdf_is_array(kids) or pairs.m_internal:
                raise ValueError(_INVALID)
            n = m.pdf_array_len(kids)
            if nodes + len(stack) + n > MAX_ITEMS * 2:
                raise ValueError(_LIMIT)
            stack.extend(m.pdf_array_get(kids, i) for i in reversed(range(n)))
            continue
        n = m.pdf_array_len(pairs)
        if not m.pdf_is_array(pairs) or n % 2:
            raise ValueError(_INVALID)
        count += n // 2
        if count > MAX_ITEMS:
            raise ValueError(_LIMIT)
        for i in range(0, n, 2):
            guard(cancel)
            key = _label(m.pdf_array_get(pairs, i))
            spec = m.pdf_array_get(pairs, i + 1)
            yield key, spec


def _specs(session, cancel, progress):
    root = _root(session)
    yield from _named(root, cancel)
    associated = get(root, "AF")
    if associated.m_internal and not m.pdf_is_array(associated):
        raise ValueError(_INVALID)
    for i in range(m.pdf_array_len(associated)):
        guard(cancel)
        yield f"Document file {i + 1}", m.pdf_array_get(associated, i)
    doc = session.doc
    native = pdf._as_pdf_document(doc)
    for index in range(len(doc)):
        guard(cancel)
        if index and not index % 512:
            progress(index, len(doc))
        page = m.pdf_lookup_page_obj(native, index)
        annots = get(page, "Annots")
        for i in range(m.pdf_array_len(annots)):
            guard(cancel)
            annot = m.pdf_array_get(annots, i)
            if m.pdf_to_name(get(annot, "Subtype")) == "FileAttachment":
                yield f"Page {index + 1}, annotation {i + 1}", get(annot, "FS")


def _entries(session, cancel, progress):
    chars = 0
    for i, (key, spec) in enumerate(_specs(session, cancel, progress)):
        if i >= MAX_ITEMS:
            raise ValueError(_LIMIT)
        ef = get(spec, "EF")
        name = get(spec, "UF")
        if not name.m_internal:
            name = get(spec, "F")
        filename = _label(name) if name.m_internal else key
        stream = get(ef, "UF")
        if not stream.m_internal:
            stream = get(ef, "F")
        if not m.pdf_is_stream(stream) or get(stream, "F").m_internal:
            raise ValueError(_INVALID)
        size = get(get(stream, "Params"), "Size")
        size = m.pdf_to_int64(size) if m.pdf_is_int(size) else None
        chars += len(key) + len(filename)
        if chars > 2_000_000:
            raise ValueError(_LIMIT)
        yield dict(key=key, name=filename, ref=m.pdf_to_num(stream), size=size), stream


def _root(session):
    return get(m.pdf_trailer(pdf._as_pdf_document(session.doc)), "Root")


def inspect(session, cancel, progress, *, revision):
    _ready(session, cancel, revision)
    root = _root(session)
    items = [row for row, _ in _entries(session, cancel, progress)]
    _ready(session, cancel, revision)
    return dict(items=items, portfolio=bool(get(root, "Collection").m_internal))


def save(session, cancel, progress, *, revision, index, entry, path):
    def check():
        _ready(session, cancel, revision)

    check()
    if Path(path).suffix.lower() != ".bin" or ":" in Path(path).name:
        raise ValueError("Choose a new .bin file for this attachment.")
    if type(index) is not int or index < 0:
        raise ValueError(_INVALID)
    pair = None
    for i, candidate in enumerate(_entries(session, cancel, progress)):
        if i == index:
            pair = candidate
    if pair is None or pair[0] != entry:
        raise ValueError("Review attachments again before extracting.")
    row, node = pair
    size = row["size"]
    if size is not None and not 0 <= size <= MAX_BYTES:
        raise ValueError("Extraction supports embedded files up to 256 MiB.")
    pdf.TOOLS.reset_mupdf_warnings()
    stream = m.pdf_open_stream(node)
    buffer = bytearray(256 * 1024)
    digest = sha256()
    total = 0
    with publish_export(path, check, allow_empty=True) as output:
        while True:
            guard(cancel)
            n = stream.fz_read(m.python_buffer_data(buffer), len(buffer))
            if not n:
                break
            total += n
            if total > MAX_BYTES or (size is not None and total > size):
                raise ValueError(_BAD)
            chunk = memoryview(buffer)[:n]
            digest.update(chunk)
            if output.write(chunk) != n:
                raise OSError(_BAD)
            if size and total % (4 * 1024 * 1024) == 0:
                progress(total, size)
        if (
            stream.m_internal.error
            or pdf.TOOLS.mupdf_warnings()
            or (size is not None and total != size)
        ):
            raise ValueError(_BAD)
        output.seek(0)
        actual = sha256()
        while data := output.read(len(buffer)):
            guard(cancel)
            actual.update(data)
        if actual.digest() != digest.digest():
            raise ValueError(_BAD)
    return dict(size=total, sha256=digest.hexdigest(), path=str(path))
