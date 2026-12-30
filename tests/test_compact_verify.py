"""Challenge the non-renumbering comparison independently of the export wrapper."""

from threading import Event

import pymupdf as pdf
import pytest

from core import compact_stream
from core.compact_verify import verify

_VALUES = (
    "/Integer 0 /Real 2.75 /Flag true /Name /West /Bytes <410042FF> "
    "/Values [1 2 null (East)] /Options << /Length 1 /DecodeParms false /Filter /Blue >>"
)


def _new(doc, value):
    number = doc.get_new_xref()
    doc.update_object(number, value)
    return number


def _source(*, packed=False):
    with pdf.open() as doc:
        for i in range(2):
            page = doc.new_page()
            page.insert_text((40, 40), f"Card {i + 1}")
            page.add_text_annot((40, 90), "Read this")
            ref = page.get_contents()[0]
            doc.update_stream(ref, doc.xref_stream(ref) + b" " * 3000, compress=False)
            doc.xref_set_key(ref, "Extra", "<< /Length 55 /Kind /Card >>")
        doc.set_metadata({"title": "Café", "author": "Alex"})
        doc.set_toc([[1, "Heading", 1], [2, "Subtitle", 2]])
        # Include a reachable cycle, repeated references and a second
        # dictionary whose value is identical but whose identity is not.
        a, b = (_new(doc, f"<< {_VALUES} >>") for _ in range(2))
        root = doc.pdf_catalog()
        doc.xref_set_key(root, "Audit", f"[{a} 0 R {a} 0 R {b} 0 R {root} 0 R]")
        _new(doc, "(unreachable)")
        return doc.tobytes(use_objstms=packed)


def _compact(raw, packed=True):
    with pdf.open(stream=raw) as doc:
        return doc.tobytes(garbage=1, deflate=True, no_new_id=True, use_objstms=packed)


def _verify(source, saved):
    updates = []
    verify(source, saved, Event(), lambda n, total: updates.append((n, total)))
    total = source.xref_length() - 1
    assert updates[0] == (0, total) and updates[-1] == (total, total)
    assert updates == sorted(set(updates))


@pytest.mark.parametrize("packed", [False, True])
def test_graph_cycles_streams_and_xref_conversion(packed, monkeypatch):
    original = _source(packed=not packed)
    compact = _compact(original, packed)
    compared = set()
    check = compact_stream.same_payload

    def stream(a, b, buffer, cancel):
        ref = pdf.mupdf.pdf_to_num(a)
        assert ref not in compared
        compared.add(ref)
        return check(a, b, buffer, cancel)

    monkeypatch.setattr(compact_stream, "same_payload", stream)
    with pdf.open(stream=original) as source, pdf.open(stream=compact) as saved:
        _verify(source, saved)
        assert all(page.get_contents()[0] in compared for page in source)
        assert not source.is_dirty and not saved.is_dirty


@pytest.fixture
def pair():
    original = _source()
    with pdf.open(stream=original) as source, pdf.open(stream=_compact(original)) as saved:
        yield source, saved


def _audit(doc):
    native = pdf._as_pdf_document(doc)
    m = pdf.mupdf
    root = m.pdf_dict_gets(m.pdf_trailer(native), "Root")
    items = m.pdf_dict_gets(root, "Audit")
    return [m.pdf_to_num(m.pdf_array_get(items, i)) for i in range(4)]


def test_reordered_null_keys_and_integer_spelling_of_integral_real(pair):
    source, saved = pair
    first = _audit(source)[0]
    source.update_object(first, "<< /A null /B null /Value 16.0 >>")
    saved.update_object(first, "<< /B null /Value 16 /A null >>")
    _verify(source, saved)


@pytest.mark.parametrize(
    "field,replacement",
    [
        ("Integer", "4294967296"),
        ("Real", "2.7501"),
        ("Flag", "false"),
        ("Name", "/west"),
        ("Bytes", "<410043FF>"),
        ("Values", "[2 1 null (East)]"),
        ("Values", "[1 2 null (East) 0]"),
        ("Values", "[1 2 false (East)]"),
        ("Options", "<< /Length 2 /DecodeParms false /Filter /Blue >>"),
        ("Options", "<< /Length 1 /DecodeParms false /Filter /Green >>"),
        ("Options", "<< /Length 1 /DecodeParms true /Filter /Blue >>"),
        ("Extra", "(unexpected)"),
    ],
)
def test_changed_reachable_values(pair, field, replacement):
    source, saved = pair
    saved.xref_set_key(_audit(saved)[0], field, replacement)
    with pytest.raises(ValueError, match="No copy was saved"):
        _verify(source, saved)


@pytest.mark.parametrize(
    "change",
    [
        "info",
        "id",
        "trailer",
        "non-index trailer fields",
        "null",
        "reference",
        "generation",
        "missing",
        "order",
        "count",
        "stream metadata",
        "stream bytes",
        "stream type",
    ],
)
def test_structural_and_payload_changes(pair, change):
    source, saved = pair
    first, _, second, root = _audit(saved)
    ref = saved[0].get_contents()[0]
    if change == "info":
        saved.set_metadata({"title": "Different"})
    elif change == "id":
        source.xref_set_key(-1, "ID", "[<0000><0102>]")
        assert source.xref_get_key(-1, "ID") != saved.xref_get_key(-1, "ID")
    elif change == "trailer":
        source.xref_set_key(-1, "Extension", "(Keep)")
    elif change == "non-index trailer fields":
        # A classic trailer has no indexing stream whose metadata we can skip.
        source.xref_set_key(-1, "Type", "/XRef")
        source.xref_set_key(-1, "Length", "27")
    elif change == "null":
        source.update_object(first, f"<< {_VALUES} /A null >>")
        saved.update_object(first, f"<< {_VALUES} /B null >>")
    elif change == "reference":
        saved.xref_set_key(root, "Audit", f"[{first} 0 R {second} 0 R {second} 0 R {root} 0 R]")
    elif change == "generation":
        saved.xref_set_key(root, "Audit", f"[{first} 0 R {first} 1 R {second} 0 R {root} 0 R]")
    elif change == "missing":
        for doc in pair:
            doc.xref_set_key(root, "Audit", "555555 0 R")
    elif change == "order":
        saved.move_page(1, 0)
    elif change == "count":
        saved.delete_page(1)
    elif change == "stream metadata":
        saved.xref_set_key(ref, "Extra", "<< /Length 99 /Kind /Card >>")
    elif change == "stream bytes":
        saved.update_stream(ref, b"q Q")
    else:
        saved.update_stream(first, b"q Q")
    with pytest.raises(ValueError, match="No copy was saved"):
        _verify(source, saved)


def test_version_and_repair_are_rejected():
    original = _source()
    raw = _compact(original, packed=False)
    with pdf.open(stream=original) as source:
        with pdf.open(stream=raw.replace(b"%PDF-1.7", b"%PDF-1.6", 1)) as changed:
            with pytest.raises(ValueError):
                _verify(source, changed)
        with pdf.open(stream=raw.split(b"startxref")[0] + b"%%EOF") as repaired:
            assert repaired.is_repaired
            with pytest.raises(ValueError):
                _verify(source, repaired)


@pytest.mark.parametrize("stop", ["start", "batch", "finish", None])
def test_iterative_chain_and_cancellation(stop):
    with pdf.open() as doc:
        doc.new_page()
        link = doc.pdf_catalog()
        for _ in range(1100):
            link = _new(doc, f"<< /Next {link} 0 R >>")
        doc.xref_set_key(doc.pdf_catalog(), "Chain", f"{link} 0 R")
        original = doc.tobytes()
    cancel = Event()
    seen = []

    def progress(n, total):
        seen.append(n)
        if stop and n == {"start": 0, "batch": 128, "finish": total}[stop]:
            cancel.set()

    with pdf.open(stream=original) as source, pdf.open(stream=original) as saved:
        if not stop:
            verify(source, saved, cancel, progress)
            assert seen[:3] == [0, 128, 256] and seen[-1] == source.xref_length() - 1
        else:
            with pytest.raises(InterruptedError):
                verify(source, saved, cancel, progress)


def test_nested_direct_containers_survive_pauses_and_python_collection(pair):
    import gc

    from core.compact_verify import _walk

    # Suspend inside direct objects. Neither loaded owner has any reference
    # outside _walk, and no borrowed PDF object may reach its caller.
    source, saved = pair
    m = pdf.mupdf
    first, _, second, _ = _audit(source)
    value = f"<< /A [<< /First {second} 0 R >> [null -4294967296]] /B [[{second} 0 R] << /Tail <810000> >>] >>"

    def read(doc):
        doc.update_object(first, value)
        return m.pdf_load_object(pdf._as_pdf_document(doc), first)

    walk = _walk(read(source), read(saved), (), (), Event())
    for _ in range(2):
        number, gen = next(walk)
        assert type(number) is type(gen) is int and (number, gen) == (second, 0)
        gc.collect()
    assert list(walk) == []
    saved.update_object(first, value.replace("810000", "810001"))
    with pytest.raises(ValueError, match="No copy was saved"):
        _verify(source, saved)
    saved.update_object(first, value)
    _verify(source, saved)


def test_abort_inside_large_direct_array_then_retry(pair):
    from core import compact_verify

    source, saved = pair
    index = _audit(source)[0]
    value = "<< /Array [" + " [null false -23 5.5 /Yes] " * 2048 + "] >>"
    for document in (source, saved):
        document.update_object(index, value)
    cancel = Event()
    m = pdf.mupdf
    loaded = [m.pdf_load_object(pdf._as_pdf_document(doc), index) for doc in (source, saved)]

    class Stop:
        count = 0

        def is_set(self):
            self.count += 1
            return self.count == 5

    with pytest.raises(InterruptedError):
        list(compact_verify._walk(*loaded, (), (), Stop()))
    assert list(compact_verify._walk(*loaded, (), (), cancel)) == []
    _verify(source, saved)
