import threading

import pytest
from pypdf import PdfReader

from core.storage import publish


def change(doc, kind, index=1, **args):
    return doc.edit(kind, index, threading.Event(), lambda *_: None, **args)


def test_roundtrip(session, source, tmp_path):
    before = source.read_bytes()
    data, raw = session.render(1, 1.5)
    assert len(raw) == data["width"] * data["height"] * 3
    rect = next(w[:4] for w in data["words"] if w[4] == "library")
    change(session, "highlight", rects=[rect])
    change(session, "rotate", angle=90)
    change(session, "undo")
    assert session.doc[1].rotation == 0
    change(session, "redo")
    path = tmp_path / "edited.pdf"
    assert not session.save(path, threading.Event())["dirty"]
    out = PdfReader(path, strict=True)
    assert len(out.pages) == 3 and out.pages[1].rotation == 90
    annot = out.pages[1]["/Annots"][0].get_object()
    assert annot["/Subtype"] == "/Highlight" and len(annot["/QuadPoints"]) == 8
    assert "library" in out.pages[1].extract_text()
    assert before == source.read_bytes()


def test_safety(session, source, tmp_path):
    before = source.read_bytes()
    with pytest.raises(FileExistsError):
        session.save(source, threading.Event())
    assert source.read_bytes() == before
    path = tmp_path / "result.pdf"
    with pytest.raises(FileExistsError):
        with publish(path) as staged:
            staged.write_bytes(b"a")
            path.write_bytes(b"b")
    assert path.read_bytes() == b"b"
    with pytest.raises(OSError):
        with publish(tmp_path / "fault.pdf") as staged:
            staged.write_bytes(b"incomplete")
            raise OSError("disk full")
    assert not (tmp_path / "fault.pdf").exists()
    assert not list(tmp_path.glob(".pdf-work-*"))


def test_cancel_and_branch(session, tmp_path):
    event = threading.Event()
    event.set()
    path = tmp_path / "out.pdf"
    with pytest.raises(InterruptedError):
        session.save(path, event)
    assert not path.exists()
    change(session, "delete")
    assert len(session.doc) == 2
    change(session, "undo")
    change(session, "duplicate")
    assert not session.future and len(session.doc) == 4
    change(session, "move", 0, target=3)
    assert "report 1" in session.doc[3].get_text()
    change(session, "undo")
    assert "report 1" in session.doc[0].get_text()
