"""Reversal keeps PDF identity, inherited geometry and working state."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from benchmarks.large import make_pdf
from core import reverse
from core.engine import Session
from core.recovery import _ops
from tests.test_append import branches, edit
from tests.test_split import _pixels


def order(doc):
    return tuple(doc.page_xref(i) for i in range(len(doc)))


def verified(source, output, mapping):
    original, updated = [PdfReader(path, strict=True) for path in (source, output)]
    assert len(updated.pages) == len(mapping)
    with pdfium.PdfDocument(source) as first, pdfium.PdfDocument(output) as second:
        for i, ref in enumerate(mapping):
            a, b = original.pages[ref], updated.pages[i]
            assert (a.rotation, tuple(a.cropbox), tuple(a.mediabox)) == (
                b.rotation,
                tuple(b.cropbox),
                tuple(b.mediabox),
            )
            assert a.extract_text() == b.extract_text()
            assert _pixels(first, ref) == _pixels(second, i)


@pytest.mark.parametrize("start,stop", [(0, 3), (1, 2), (1, 3), (0, 1), (2, 3)])
def test_branch_positions_and_repeat_reversal(tmp_path, start, stop):
    source = tmp_path / "Branches.pdf"
    branches(source)
    original = source.read_bytes()
    output = tmp_path / "Reverse.pdf"
    restored = tmp_path / "Back.pdf"
    expected = list(range(4))
    span = slice(start, stop + 1)
    expected[span] = expected[span][::-1]
    with closing(Session(source)) as s:
        before = order(s.doc)
        result = tuple(before[i] for i in expected)
        edit(s, "reverse", first=start, last=stop)
        assert order(s.doc) == result
        edit(s, "undo")
        assert order(s.doc) == before
        edit(s, "redo")
        assert order(s.doc) == result
        s.save(output, Event())
        edit(s, "reverse", first=start, last=stop)
        assert order(s.doc) == before
        s.save(restored, Event())
    verified(source, output, expected)
    verified(source, restored, range(4))
    assert original == source.read_bytes()


@pytest.mark.parametrize("key", ["PageLabels", "StructTreeRoot", "MarkInfo", "Threads"])
def test_position_dependent_structures_refuse_without_changes(tmp_path, key):
    source = tmp_path / "Special.pdf"
    with pdf.open() as doc:
        doc.new_page()
        doc.new_page()
        doc.xref_set_key(doc.pdf_catalog(), key, "[]" if key == "Threads" else "<<>>")
        doc.save(source)
    original = source.read_bytes()
    with closing(Session(source)) as s:
        state = s.state()
        with pytest.raises(ValueError, match="labels"):
            edit(s, "reverse", first=0, last=1)
        assert state == s.state()
    assert original == source.read_bytes() and not list(tmp_path.rglob("*.dpapi"))


def test_cancellation_after_branch_update_preserves_state(tmp_path, monkeypatch):
    source = tmp_path / "Branches.pdf"
    branches(source)
    original = source.read_bytes()
    with closing(Session(source)) as s:
        edit(s, "rotate", angle=90)
        before = s.state(), order(s.doc)
        (record,) = tmp_path.rglob("*.dpapi")
        saved_record = record.read_bytes()
        cancel = Event()
        put = reverse.m.pdf_dict_puts

        def interrupt(node, key, obj):
            put(node, key, obj)
            if key == "Kids":
                cancel.set()

        monkeypatch.setattr(reverse.m, "pdf_dict_puts", interrupt)
        with pytest.raises(InterruptedError):
            s.edit("reverse", 0, cancel, print, first=0, last=3)
        assert cancel.is_set()
        assert (s.state(), order(s.doc)) == before and s.doc[0].rotation == 180
        assert record.read_bytes() == saved_record
    assert original == source.read_bytes()


@pytest.mark.parametrize(
    "fields",
    [
        {"first": 1, "last": 1},
        {"first": -1, "last": 1},
        {"first": 0, "last": False},
        {"first": 0.0, "last": 1},
        {"first": False, "last": 2},
        {"first": 1, "last": 0},
        {"first": 0, "last": 2**31},
        {"first": 0, "last": "2"},
        {"first": 0, "last": 1, "extra": 0},
        {"first": 0},
        {"last": 1},
        {},
    ],
)
def test_invalid_records_are_not_replayed_or_serialized(fields):
    op = dict(kind="reverse", page=0, **fields)
    for decode in (True, False):
        with pytest.raises(ValueError):
            _ops([op], decode=decode)


def test_common_ancestor_keeps_inherited_boxes_and_fonts(tmp_path):
    source = tmp_path / "Blocks.pdf"
    make_pdf(source, 201)
    original = source.read_bytes()
    output = tmp_path / "Blocks reversed.pdf"
    with closing(Session(source)) as s:
        edit(s, "reverse", first=0, last=200)
        for index in range(201):
            keys = s.doc.xref_get_keys(s.doc.page_xref(index))
            assert not set(keys).intersection({"Resources", "MediaBox", "CropBox", "Rotate"})
        s.save(output, Event())
    with pdfium.PdfDocument(source) as first, pdfium.PdfDocument(output) as second:
        for i in [0, 1, 99, 100, 101, 199, 200]:
            assert _pixels(first, 200 - i) == _pixels(second, i)
    assert original == source.read_bytes()


def test_stale_endpoints_preserve_prior_state(session):
    state = session.state()
    with pytest.raises(ValueError, match="outside"):
        edit(session, "reverse", first=0, last=len(session.doc))
    assert session.state() == state
