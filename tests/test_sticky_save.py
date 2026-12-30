"""Verify sticky notes across both Save Copy readers, including staged faults."""

from contextlib import closing
from pathlib import Path
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader

from core import engine, snapshot, storage

COMMENT = "Étage 2\n入口 \U0001f4cc"


@pytest.fixture(params=["native", "pypdf"])
def reader(request, tmp_path, monkeypatch):
    if request.param == "pypdf":
        if not storage._protected_staging(tmp_path):
            pytest.skip("Forced large-file inspection requires protected staging")
        monkeypatch.setattr(engine, "_MAPPING_LIMIT", 1)
    return request.param


def alter(data, fault):
    with pdf.open(stream=data, filetype="pdf") as staged:
        (entry,) = staged[0].annot_xrefs()
        note = entry[0]
        normal = int(staged.xref_get_key(note, "AP/N")[1].split()[0])
        if fault in ("Popup", "reverse link"):
            popup = staged.get_new_xref()
            staged.update_object(
                popup,
                f"<</Type/Annot/Subtype/Popup/Rect[40 40 200 100]/Parent {note} 0 R>>",
            )
            if fault == "Popup":
                staged.xref_set_key(note, "Popup", f"{popup} 0 R")
            else:
                # Independently linked from the page even with /Popup missing.
                staged.xref_set_key(staged.page_xref(0), "Annots", f"[{note} 0 R {popup} 0 R]")
        elif fault == "drawing":
            staged.update_stream(normal, b"q Q\n")
        else:
            # Translate a 16x16 note without changing its size or appearance.
            edits = {
                "Rect": "[48 726 64 742]",
                "P": f"{staged.page_xref(1)} 0 R",
                "Name": "/Help",
                "NM": "(untracked)",
                "Contents": "(Different note)",
                "F": "4",
                "AP": "null",
                "C": "[1 1 1]",
                "CA": "0",
                "BBox": "[0 0 17 16]",
                "Matrix": "[1 0 0 1 1 0]",
            }
            target = normal if fault in ("BBox", "Matrix") else note
            staged.xref_set_key(target, fault, edits[fault])
        return staged.tobytes(no_new_id=True)


def inspect(path, index, comment, identifier):
    with closing(PdfReader(path, strict=True)) as reader:
        page = reader.pages[index]
        (ref,) = page["/Annots"]
        note = ref.get_object()
        assert note.raw_get("/P") == page.indirect_reference
        assert note["/NM"] == identifier and note["/Contents"] == comment
        assert note["/Subtype"] == "/Text" and note["/Name"] == "/Note"
        assert note["/C"] == [1, 1, 0] and note["/F"] == 28
        assert note["/Rect"] == [40, 726, 56, 742]
        assert note["/AP"]["/N"]["/BBox"] == [0, 0, 16, 16]
        assert not {"/Popup", "/Parent", "/T", "/QuadPoints"} & note.keys()
    with pdf.open(path) as doc:
        # The writer drops unreachable objects, including the original auto-popup.
        types = [doc.xref_get_key(i, "Subtype")[1] for i in range(1, doc.xref_length())]
        assert types.count("/Text") == 1 and "/Popup" not in types


@pytest.mark.parametrize(
    "fault",
    [
        "Rect",
        "P",
        "Name",
        "NM",
        "Contents",
        "F",
        "AP",
        "C",
        "CA",
        "BBox",
        "Matrix",
        "drawing",
        "Popup",
        "reverse link",
    ],
)
def test_note_rejected_before_publication_and_clean_retry(
    source, tmp_path, monkeypatch, reader, fault
):
    original = source.read_bytes()
    out = tmp_path / "Reviewed.pdf"
    write = snapshot.write

    def corrupt(document, target, cancel):
        write(document, target, cancel)
        if isinstance(target, Path):
            assert reader == "native"
            target.write_bytes(alter(target.read_bytes(), fault))
        else:
            target.seek(0)
            revised = alter(target.read(), fault)
            target.seek(0)
            target.write(revised)
            target.truncate()

    with closing(engine.Session(source)) as session:
        state = session.edit("note", 0, Event(), None, point=[40, 50], comment=COMMENT)
        (note,) = session.marks(0, Event())["marks"]
        (journal,) = tmp_path.rglob("*.dpapi")
        checkpoint = journal.read_bytes()
        with monkeypatch.context() as patch:
            patch.setattr(snapshot, "write", corrupt)
            with pytest.raises(ValueError, match="mark verification failed"):
                session.save(out, Event())
        assert not out.exists() and not list(tmp_path.rglob(".pdf-work-*"))
        assert session.state() == state and journal.read_bytes() == checkpoint
        assert not session.save(out, Event())["dirty"]
    inspect(out, 0, COMMENT, note["identifier"])
    assert source.read_bytes() == original and not journal.exists()


def test_updated_note_and_removal_follow_page_moves(source, tmp_path, reader):
    original = source.read_bytes()
    previous = "RetiredNoteText"
    updated, removed = tmp_path / "Updated.pdf", tmp_path / "Removed.pdf"
    with closing(engine.Session(source)) as session:
        session.edit("note", 0, Event(), None, point=[40, 50], comment=previous)
        (note,) = session.marks(0, Event())["marks"]
        key = note["identifier"]
        session.edit("rotate", 0, Event(), None, angle=90)
        session.edit("move", 0, Event(), None, target=2)
        session.edit("comment", 2, Event(), None, identifier=key, comment=COMMENT)
        session.save(updated, Event())
        inspect(updated, 2, COMMENT, key)
        assert previous.encode() not in updated.read_bytes()
        session.edit("remove_mark", 2, Event(), None, identifier=key)
        session.save(removed, Event())
    with closing(PdfReader(removed, strict=True)) as check:
        assert not any(page.get("/Annots") for page in check.pages)
    with pdf.open(removed) as doc:
        assert all(
            doc.xref_get_key(i, "Subtype")[1] not in ("/Text", "/Popup")
            for i in range(1, doc.xref_length())
        )
    assert source.read_bytes() == original


def test_foreign_popup_survives_new_note_and_highlight(tmp_path, reader):
    source, out = tmp_path / "Imported.pdf", tmp_path / "Review.pdf"
    with pdf.open() as document:
        page = document.new_page(width=320, height=240)
        page.insert_text((20, 80), "Check dimensions")
        imported = page.add_text_annot((140, 40), "Existing")
        imported.set_info(title="First reviewer")
        document.save(source)
    original = source.read_bytes()
    with closing(engine.Session(source)) as session:
        session.edit("note", 0, Event(), None, point=[40.125, 50.5], comment=COMMENT)
        word = session.render(0, 1)[0]["words"][0]
        session.edit("highlight", 0, Event(), None, mark="highlight", rects=[word[:4]])
        session.save(out, Event())
    with closing(PdfReader(out, strict=True)) as check:
        page = check.pages[0]
        old, popup, new, highlight = page["/Annots"]
        assert old.get_object().raw_get("/Popup") == popup
        assert old.get_object()["/T"] == "First reviewer"
        assert popup.get_object().raw_get("/Parent") == old
        assert "/Popup" not in new.get_object() and new.get_object()["/Contents"] == COMMENT
        assert highlight.get_object()["/Subtype"] == "/Highlight"
    assert source.read_bytes() == original
