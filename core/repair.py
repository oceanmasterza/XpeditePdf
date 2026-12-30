"""Rebuild a damaged PDF index into an independently checked, separate file."""

from contextlib import closing
from hashlib import sha256
from pathlib import Path
from time import monotonic

import pymupdf as pdf

from .engine import REPAIR_REASON, allows_copy, check_page_objects, guard, open_pdf, restrictions
from .storage import publish_export

m = pdf.mupdf
_REFUSE = (
    "Repair is available only for a reconstructed, unprotected PDF without forms or signatures."
)
_FAILED = "The reconstructed PDF could not be verified. No copy was saved."


def _ready(session, cancel, revision):
    guard(cancel)
    session.unchanged()
    if (
        type(revision) is not int
        or revision != session.revision
        or session.past
        or session.future
        or session.reason != REPAIR_REASON
        or not allows_copy(session)
        or not session.doc.permissions & pdf.PDF_PERM_ASSEMBLE
    ):
        raise ValueError(_REFUSE)


def _restore_info(doc):
    """MuPDF can omit /Info when the final index is a surviving XRef stream.

    Trust only an explicit pointer on a matching final trailer with an intact
    stream terminator and no previous revision. Never infer from orphan text.
    """
    native = pdf._as_pdf_document(doc)
    trailer = m.pdf_trailer(native)
    if m.pdf_dict_gets(trailer, "Info").m_internal:
        return False
    number = doc.xref_length() - 1
    entry = m.ll_pdf_get_xref_entry_no_change(native.m_internal, number)
    if not entry or entry.type != "n" or entry.stm_ofs <= 0:
        return False
    node = m.pdf_load_object(native, number)
    get = m.pdf_dict_gets
    if (
        m.pdf_to_name(get(node, "Type")) != "XRef"
        or get(node, "Prev").m_internal
        or get(node, "Encrypt").m_internal
        or m.pdf_to_int(get(node, "Size")) != number + 1
        or not m.pdf_is_array(get(node, "ID"))
        or m.pdf_array_len(get(node, "ID")) != 2
        or any(m.pdf_objcmp(get(node, key), get(trailer, key)) for key in ("Root", "ID"))
    ):
        return False
    info = get(node, "Info")
    if not m.pdf_is_indirect(info) or not m.pdf_is_dict(info) or m.pdf_is_stream(info):
        return False
    length = get(node, "Length")
    if not m.pdf_is_int(length) or m.pdf_to_int64(length) <= 0:
        return False
    with Path(doc.name).open("rb") as file:
        file.seek(entry.stm_ofs + m.pdf_to_int64(length))
        tail = file.read(129)
    if len(tail) > 128 or tail.split() != [b"endstream", b"endobj"]:
        return False
    m.pdf_dict_puts(trailer, "Info", info)
    return True


def _objects(doc, cancel):
    from .references import reachable

    native = pdf._as_pdf_document(doc)
    total = doc.xref_length()
    pages = set()
    for index in range(len(doc)):
        if not index % 128:
            guard(cancel)
        pages.add(doc.page_xref(index))
    seen = set()
    for number in reachable(iter((m.pdf_trailer(native),)), cancel):
        if not 0 < number < total:
            raise ValueError(f"Missing PDF object {number}. The file may be incomplete.")
        entry = m.ll_pdf_get_xref_entry_no_change(native.m_internal, number)
        if not entry or entry.type not in ("n", "o"):
            raise ValueError(f"Missing PDF object {number}. The file may be incomplete.")
        seen.add(number)
    detached = 0
    kept = {"images": 0, "links": 0, "annotations": 0}
    omitted = {"images": 0, "metadata": 0, "streams": 0}
    for number in range(1, total):
        if not number % 128:
            guard(cancel)
        entry = m.ll_pdf_get_xref_entry_no_change(native.m_internal, number)
        if not entry or entry.type not in ("n", "o"):
            continue
        node = m.pdf_load_object(native, number)
        if m.pdf_is_dict(node):
            name = m.pdf_to_name(m.pdf_dict_gets(node, "Type"))
            subtype = m.pdf_to_name(m.pdf_dict_gets(node, "Subtype"))
            if number in seen:
                if subtype == "Image":
                    kept["images"] += 1
                elif subtype == "Link":
                    kept["links"] += 1
                elif name == "Annot":
                    kept["annotations"] += 1
            elif subtype == "Image":
                omitted["images"] += 1
            elif name == "Metadata" or any(
                m.pdf_dict_gets(node, key).m_internal
                for key in ("Title", "Author", "Creator", "Producer", "CreationDate")
            ):
                omitted["metadata"] += 1
            elif m.pdf_obj_num_is_stream(native, number):
                omitted["streams"] += 1
            if name == "Page" and number not in pages:
                raise ValueError(
                    f"Page object {number} is outside the page tree. Its position is unknown."
                )
            if (
                name in ("Sig", "DocTimeStamp")
                or m.pdf_dict_gets(node, "ByteRange").m_internal
                or m.pdf_to_name(m.pdf_dict_gets(node, "Filter")) in ("Standard", "Adobe.PubSec")
            ):
                raise ValueError(_REFUSE)
        if number not in seen:
            detached += 1
    return len(seen), detached, kept, omitted


def _page(doc, index):
    from .page_objects import page_text

    page = doc[index]
    size = page.rect
    if size.is_empty or size.is_infinite or max(size.width, size.height) > 2000000:
        raise ValueError(f"Cannot determine the dimensions of page {index + 1}.")
    scale = min(1, 768 / max(size.width, size.height))
    text = page_text(page)
    image = page.get_pixmap(matrix=pdf.Matrix(scale, scale), alpha=False, annots=True)
    if pdf.TOOLS.mupdf_warnings():
        raise ValueError(f"Page {index + 1} has unresolved drawing or text errors. Repair stopped.")
    return (
        page.xref,
        tuple(size),
        page.rotation,
        sha256(text.encode("utf8")).digest(),
        image.width,
        image.height,
        sha256(image.samples_mv).digest(),
    )


def _review(doc, cancel, progress, size):
    from .compact import _check_buffers

    if (
        restrictions(doc) != REPAIR_REASON
        or not doc.permissions & pdf.PDF_PERM_COPY
        or not doc.permissions & pdf.PDF_PERM_ASSEMBLE
    ):
        raise ValueError(_REFUSE)
    if not 12 <= m.pdf_version(pdf._as_pdf_document(doc)) <= 17:
        raise ValueError("Repair supports PDF versions 1.2 through 1.7.")
    pdf.TOOLS.reset_mupdf_warnings()
    check_page_objects(doc, cancel)
    _check_buffers(doc, size, cancel)
    restored_info = _restore_info(doc)
    used, detached, kept, omitted = _objects(doc, cancel)
    if pdf.TOOLS.mupdf_warnings():
        raise ValueError("The PDF still has unreadable objects. No copy was saved.")
    digest = sha256()
    empty = []
    last = 0
    for index in range(len(doc)):
        guard(cancel)
        digest.update(repr(_page(doc, index)).encode("ascii"))
        if not doc[index].get_contents() and not doc[index].annot_xrefs():
            empty.append(index + 1)
        now = monotonic()
        if now - last >= 0.1 or index + 1 == len(doc):
            progress(index + 1, len(doc))
            last = now
    guard(cancel)
    return dict(
        count=len(doc),
        objects=used,
        detached=detached,
        kept=kept,
        restored_info=restored_info,
        omitted=omitted,
        empty=empty[:30],
        empty_count=len(empty),
        digest=digest.hexdigest(),
    )


def inspect(session, cancel, progress, *, revision):
    _ready(session, cancel, revision)
    with open_pdf(session.path) as source:
        result = _review(source, cancel, progress, session.stamp[2])
    _ready(session, cancel, revision)
    return result


def _write(doc, output, cancel):
    from . import large_xref, snapshot

    if restrictions(doc) != REPAIR_REASON:
        raise ValueError(_REFUSE)
    native = pdf._as_pdf_document(doc)
    options = m.PdfWriteOptions()
    options.do_garbage = 1
    options.do_preserve_metadata = 1
    options.dont_regenerate_id = 1
    options.do_encrypt = pdf.PDF_ENCRYPT_NONE
    options.permissions = 4095
    native.m_internal.resynth_required = 0
    sink = snapshot._Sink(output, cancel)
    try:
        snapshot._buffered_write(native, sink, options)
    except Exception:
        sink.check()
        raise
    sink.check()
    guard(cancel)
    large_xref.finalize(output, cancel)
    output.flush()


def _verify(source, output, cancel, progress):
    from pypdf import PdfReader

    from . import compact_verify, stage

    output.seek(0)
    with closing(PdfReader(output, strict=True)) as independent:
        if independent.is_encrypted or len(independent.pages) != len(source):
            raise ValueError(_FAILED)
        for index, page in enumerate(independent.pages):
            guard(cancel)
            if page.indirect_reference.idnum != source.page_xref(index):
                raise ValueError(_FAILED)
    with stage.reopen(output) as saved:
        if restrictions(saved):
            raise ValueError(_FAILED)
        compact_verify._compare(source, saved, cancel, lambda *_: None, reconstructed=True)
        last = 0
        for i in range(len(source)):
            guard(cancel)
            if _page(source, i) != _page(saved, i):
                raise ValueError(_FAILED)
            now = monotonic()
            if now - last >= 0.1 or i + 1 == len(source):
                progress(i + 1, len(source))
                last = now


def save(session, cancel, progress, *, revision, path, review):
    from pypdf.errors import PyPdfError

    def unchanged():
        _ready(session, cancel, revision)

    unchanged()
    if Path(path).suffix.lower() != ".pdf":
        raise ValueError("Choose a new PDF filename.")
    count = len(session.doc)
    with open_pdf(session.path) as source:
        actual = _review(source, cancel, lambda n, _: progress(n, count * 2), session.stamp[2])
        if actual != review or actual["count"] != count:
            raise ValueError("The repair review changed. Review the document again.")
        with publish_export(path, unchanged) as output:
            with open_pdf(session.path) as candidate:
                # Opening the damaged original again emits expected index diagnostics.
                # Any new warning during writing or staged reading is a failure.
                pdf.TOOLS.reset_mupdf_warnings()
                if _restore_info(candidate) != actual["restored_info"]:
                    raise ValueError(_FAILED)
                _write(candidate, output, cancel)
                if pdf.TOOLS.mupdf_warnings():
                    raise ValueError(_FAILED)
            guard(cancel)
            try:
                _verify(source, output, cancel, lambda n, _: progress(count + n, count * 2))
            except (
                ValueError,
                RuntimeError,
                TypeError,
                LookupError,
                PyPdfError,
                m.FzErrorBase,
            ) as exc:
                raise ValueError(_FAILED) from exc
            unchanged()
    return dict(count=count, path=str(path))
