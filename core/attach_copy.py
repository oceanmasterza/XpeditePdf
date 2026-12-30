"""Create the first document attachment index in a verified new PDF copy."""

from contextlib import ExitStack, closing
from hashlib import sha256
from pathlib import Path
from unicodedata import category

import pymupdf as pdf

from . import compact_verify, large_xref, snapshot, stage
from .attachments import _ready, get, m
from .compact import _check_buffers
from .engine import check_page_objects, guard, open_pdf, restrictions
from .storage import identity, lock_source, publish_export

MAX_TOTAL = 32 * 1024 * 1024
MAX_FILES = 32
_BAD = "The new PDF attachments could not be verified."


def _root(doc):
    return get(m.pdf_trailer(pdf._as_pdf_document(doc)), "Root")


def _prepare(doc, cancel, size):
    root = _root(doc)
    names = get(root, "Names")
    if (
        restrictions(doc)
        or m.pdf_version(pdf._as_pdf_document(doc)) != 17
        or get(root, "Collection").m_internal
        or get(names, "EmbeddedFiles").m_internal
        or names.m_internal
        and (not m.pdf_is_dict(names) or m.pdf_is_indirect(names))
    ):
        raise ValueError(
            "Adding files requires PDF 1.7 without a portfolio, attachment index or shared Names dictionary."
        )
    check_page_objects(doc, cancel)
    _check_buffers(doc, size, cancel)
    return bool(names.m_internal)


def _add(doc, inputs, cancel):
    pairs = []
    expected = []
    for i, (path, stream, stamp) in enumerate(inputs, 1):
        guard(cancel)
        data = stream.read(stamp[2] + 1)
        if len(data) != stamp[2]:
            raise ValueError("An attachment changed while reading.")
        number = doc.get_new_xref()
        doc.update_object(number, "<</Type/EmbeddedFile>>")
        doc.update_stream(number, data, compress=False)
        doc.xref_set_key(number, "Params", f"<</Size {len(data)}>>")
        name = "<FEFF" + path.name.encode("utf-16-be").hex() + ">"
        key = f"Attachment {i:03}"
        pairs.append(
            f"({key}) <</Type/Filespec/F{name}/UF{name}/EF<</F {number} 0 R/UF {number} 0 R>>>>"
        )
        expected.append((key, path.name, len(data), sha256(data).digest()))
    doc.xref_set_key(
        doc.pdf_catalog(), "Names/EmbeddedFiles", "<</Names [" + " ".join(pairs) + "]>>"
    )
    return expected


def _verify(output, original, had_names, expected, cancel, progress):
    from pypdf import PdfReader

    output.seek(0)
    with closing(PdfReader(output, strict=True)) as reader:
        pairs = reader.root_object["/Names"]["/EmbeddedFiles"]["/Names"]
        if len(pairs) != 2 * len(expected):
            raise ValueError(_BAD)
        for i, (key, name, size, digest) in enumerate(expected):
            guard(cancel)
            spec = pairs[2 * i + 1]
            embedded = spec["/EF"]
            if (
                pairs[2 * i] != key
                or spec["/UF"] != name
                or spec["/F"] != name
                or embedded.raw_get("/UF") != embedded.raw_get("/F")
            ):
                raise ValueError(_BAD)
            stream = embedded["/F"]
            if stream["/Params"]["/Size"] != size or sha256(stream.get_data()).digest() != digest:
                raise ValueError(_BAD)
    with stage.reopen(output) as saved:
        if restrictions(saved):
            raise ValueError(_BAD)
        # Undo only the added dictionary in memory. Every other reachable
        # object, stream and page must still agree with the locked original.
        root = _root(saved)
        if had_names:
            m.pdf_dict_dels(get(root, "Names"), "EmbeddedFiles")
        else:
            m.pdf_dict_dels(root, "Names")
        compact_verify.verify(original, saved, cancel, progress)


def save(session, cancel, progress, *, revision, files, path):
    inputs = []

    def check():
        _ready(session, cancel, revision)
        if session.past or not session.doc.permissions & pdf.PDF_PERM_MODIFY:
            raise ValueError("Save and reopen an editable copy before adding files.")
        if any(identity(p) != stamp for p, _, stamp in inputs):
            raise ValueError("An attachment changed while reading.")

    check()
    if (
        Path(path).suffix.lower() != ".pdf"
        or type(files) is not list
        or not 1 <= len(files) <= MAX_FILES
    ):
        raise ValueError("Choose one to 32 attachments and a new PDF filename.")
    with ExitStack() as stack:
        total = 0
        for item in files:
            guard(cancel)
            p = Path(item)
            if (
                not p.is_absolute()
                or not p.is_file()
                or ":" in p.name
                or any(category(c).startswith("C") for c in p.name)
            ):
                raise ValueError("Choose regular files with plain filenames.")
            stream = stack.enter_context(lock_source(p))
            stamp = identity(p)
            total += stamp[2]
            if total > MAX_TOTAL:
                raise ValueError("Choose up to 32 MiB of attachments in total.")
            inputs.append((p, stream, stamp))
        with publish_export(path, check) as output:
            with open_pdf(session.path) as candidate:
                had_names = _prepare(candidate, cancel, session.stamp[2])
                expected = _add(candidate, inputs, cancel)
                snapshot.compress(candidate, output, cancel, None, pack_objects=False)
                large_xref.finalize(output, cancel)
                output.flush()
            with open_pdf(session.path) as original:
                _verify(output, original, had_names, expected, cancel, progress)
            check()
    return dict(count=len(files), size=total, path=str(path))
