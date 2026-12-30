"""Exercise numbering through the same edit journal, replay and writer as Editor."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader

from core import engine, snapshot
from core.engine import Session
from core.number_options import check_history, label, validate
from core.recovery import _ops
from tests.test_append import edit

SETTINGS = dict(
    first=0, last=3, start=98, digits=2, prefix="P-", suffix="", position="bottom-center"
)
RECORD = dict(SETTINGS, page=0, kind="number_pages")


@pytest.mark.parametrize(
    "delta",
    [
        {"first": False},
        {"last": False},
        {"first": 2.0},
        {"first": 3},
        {"first": -1},
        {"last": 2**31},
        {"first": 5, "last": 3},
        {"page": True},
        {"page": -1},
        {"start": 999999998},
        {"start": -1},
        {"start": False},
        {"digits": 0},
        {"digits": 10},
        {"digits": 2.0},
        {"position": "middle"},
        {"prefix": "é"},
        {"prefix": "a" * 25},
        {"prefix": b"123"},
        {"suffix": "\n"},
        {"suffix": "A\x7f"},
        {"random": 42},
    ],
)
def test_invalid_parameters_never_enter_journal_or_replay(delta):
    for decode in (True, False):
        with pytest.raises(ValueError):
            _ops([dict(RECORD, **delta)], decode=decode)


def test_label_padding_does_not_wrap_or_interpret_placeholders():
    op = dict(RECORD, start=0, digits=9, first=1, prefix="{n} (", suffix=") ")
    validate(op, 3)
    assert label(op, 1) == "{n} (000000000) "
    assert label(op, 2) == "{n} (000000001) "
    with pytest.raises(ValueError):
        label(op, 3)
    with pytest.raises(ValueError):
        validate(op, 2)
    with pytest.raises(ValueError):
        validate(dict(op, page=3), 3)
    with pytest.raises(ValueError):
        validate({k: v for k, v in op.items() if k != "suffix"})
    assert label(RECORD, 2) == "P-100"
    assert _ops(_ops([op], decode=False), decode=True) == [op]


@pytest.mark.parametrize(
    "kind",
    [
        "rotate",
        "crop_page",
        "delete",
        "append",
        "move",
        "reverse",
        "duplicate",
        "image",
        "replace",
        "ocr_range",
        "correct_ocr",
    ],
)
def test_finished_layout_required_also_on_recovery(kind):
    with pytest.raises(ValueError, match="Undo page numbering"):
        check_history([RECORD, {"kind": kind, "page": 0}])


def test_multiple_ranges_and_undo_redo(session, source, tmp_path):
    original = source.read_bytes()
    changes = edit(session, "number_pages", **dict(SETTINGS, first=1, start=99))
    assert changes["numbered"] and changes["dirty"]
    assert "P-98" not in session.doc[0].get_text()
    with pytest.raises(ValueError, match="already numbered"):
        edit(session, "number_pages", **dict(SETTINGS, last=2))
    with pytest.raises(ValueError, match="Undo page numbering"):
        edit(session, "delete")
    assert session.state() == changes
    edit(session, "number_pages", **dict(SETTINGS, last=1, position="top-left"))
    assert "P-98" in session.doc[0].get_text()
    assert edit(session, "undo")["numbered"]
    assert "P-98" not in session.doc[0].get_text()
    assert "P-99" in session.doc[1].get_text()
    assert not edit(session, "undo")["numbered"]
    assert not session.state()["dirty"]
    assert edit(session, "redo")["numbered"]
    edit(session, "redo")
    session.save(tmp_path / "Both.pdf", Event())
    with PdfReader(tmp_path / "Both.pdf", strict=True) as result:
        assert all(f"P-{98 + i}" in page.extract_text() for i, page in enumerate(result.pages))
    assert source.read_bytes() == original


def test_checkpoint_after_reorder_survives_recovery_and_undo(tmp_path, source):
    before = source.read_bytes()
    with closing(Session(source)) as first:
        edit(first, "reverse", first=0, last=2)
        edit(first, "crop_page", margins=[25, 20, 20, 20])
        edit(first, "rotate", angle=90)
        edit(first, "number_pages", **SETTINGS)
        edit(first, "highlight", rects=[[91, 97, 132, 115]])
    with closing(Session(source)) as second:
        (ref,) = second.journal.scan()
        state = second.recover(ref["id"], Event())
        assert state["numbered"] and state["dirty"]
        assert second.doc[0].first_annot is not None
        edit(second, "undo")
        assert second.doc[0].first_annot is None
        assert "P-98" in second.doc[0].get_text()
        edit(second, "undo")
        assert "P-98" not in second.doc[0].get_text()
        assert second.doc[0].rotation == 90
        edit(second, "redo")
        saved = second.save(tmp_path / "Recovered.pdf", Event())
        assert not saved["dirty"] and saved["numbered"]
    assert source.read_bytes() == before
    with PdfReader(tmp_path / "Recovered.pdf", strict=True) as result:
        for i, page in enumerate(result.pages):
            assert f"Field report {3 - i}" in page.extract_text()
            assert f"P-{98 + i}" in page.extract_text()


def test_cancel_after_first_progress_preserves_changes_and_history(session, tmp_path):
    edit(session, "rotate", angle=90)
    state = session.state()
    (record,) = tmp_path.rglob("*.dpapi")
    before = record.read_bytes()
    cancelled = Event()
    updates = []

    def stop(done, total):
        updates.append((done, total))
        cancelled.set()

    with pytest.raises(InterruptedError):
        session.edit("number_pages", 0, cancelled, stop, **SETTINGS)
    assert updates == [(1, 3)]
    assert session.state() == state and session.doc[0].rotation == 90
    assert "P-98" not in session.doc[0].get_text()
    assert record.read_bytes() == before


@pytest.mark.parametrize("large", [False, True])
def test_staged_verification_through_both_readers(session, tmp_path, monkeypatch, large):
    edit(session, "number_pages", **SETTINGS)
    if large:
        monkeypatch.setattr(engine, "_MAPPING_LIMIT", 0)
    session.save(tmp_path / "Export.pdf", Event())
    assert not session.state()["dirty"]


@pytest.mark.parametrize("target", ["typeface", "resources", "program", "rotate", "order"])
def test_changed_saved_page_aborts_publication(session, tmp_path, monkeypatch, target):
    edit(session, "number_pages", **SETTINGS)
    original = snapshot.write
    output = tmp_path / "Export.pdf"
    (record,) = tmp_path.rglob("*.dpapi")
    before = record.read_bytes()

    def corrupted(doc, destination, cancel, **kwargs):
        with pdf.open(stream=doc.tobytes(), filetype="pdf") as other:
            page = other[1]
            if target == "typeface":
                (font,) = [ref[0] for ref in page.get_fonts() if ref[4].startswith("AstraNumber")]
                other.xref_set_key(font, "BaseFont", "/Courier")
            elif target == "resources":
                other.xref_set_key(page.xref, "Resources", "<<>>")
            elif target == "program":
                other.update_stream(page.get_contents()[-1], b"q Q")
            elif target == "rotate":
                page.set_rotation(180)
            elif target == "order":
                refs = " ".join(f"{n} 0 R" for n in reversed(page.get_contents()))
                other.xref_set_key(page.xref, "Contents", "[" + refs + "]")
            original(other, destination, cancel, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(snapshot, "write", corrupted)
        with pytest.raises(ValueError, match="page numbers"):
            session.save(output, Event())
    assert not output.exists() and session.state()["dirty"]
    assert record.read_bytes() == before
    assert not list(tmp_path.glob(".pdf-work-*"))
    session.save(output, Event())
    assert output.exists()


def _resource_fixture(path, resource):
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 120), "Linear scale")
        kind, ref = doc.xref_get_key(page.xref, "Resources")
        assert kind == "xref"
        doc.xref_set_key(int(ref.split()[0]), "Properties", resource)
        doc.save(path)


def test_oversized_resources_refused_before_journalling(tmp_path):
    source = tmp_path / "Dense resources.pdf"
    _resource_fixture(source, "<<" + "".join(f"/K{n} {n} " for n in range(257)) + ">>")
    with closing(Session(source)) as session:
        with pytest.raises(ValueError, match="resources"):
            edit(session, "number_pages", **dict(SETTINGS, last=1))
        assert not session.past and not session.state()["dirty"]
    assert not list(tmp_path.rglob("*.dpapi"))


def test_native_writer_normalises_integral_real_values(tmp_path):
    source = tmp_path / "Integral.pdf"
    _resource_fixture(source, "<< /Meter << /Scale 1200 >> >>")
    # Preserve offsets and insert a real the native writer would shorten.
    encoded = source.read_bytes()
    assert encoded.count(b"/Scale 1200") == 1
    source.write_bytes(encoded.replace(b"/Scale 1200", b"/Scale 12.0"))
    with closing(Session(source)) as session:
        edit(session, "number_pages", **dict(SETTINGS, last=1))
        session.save(tmp_path / "Numbers.pdf", Event())
    with PdfReader(tmp_path / "Numbers.pdf", strict=True) as output:
        assert output.pages[0]["/Resources"]["/Properties"]["/Meter"]["/Scale"] == 12


@pytest.mark.parametrize(
    "real,wrong", [(12.0, 13), (12.5, 12), (16777216.0, 16777217), (0.0, 1 << 32)]
)
def test_real_normalisation_is_exact(real, wrong):
    from core.stream_check import check_tree

    m = pdf.mupdf
    value = m.pdf_new_real(real)
    with pytest.raises(ValueError, match="streams"):
        check_tree(value, m.pdf_new_int(wrong), bytearray(32), set(), Event())
    if real.is_integer():
        check_tree(value, m.pdf_new_int(int(real)), bytearray(32), set(), Event())
        with pytest.raises(ValueError, match="streams"):
            check_tree(m.pdf_new_int(int(real)), value, bytearray(32), set(), Event())
