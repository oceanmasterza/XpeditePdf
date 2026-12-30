"""Integrity checks for the engine, independent of the desktop event loop."""

import json
from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import ImageChops
from pypdf import PdfReader

from core.engine import Session
from core.worker import run


def edit(session, kind, page=0, cancel=None, **kwargs):
    return session.edit(kind, page, cancel or Event(), lambda *_: None, **kwargs)


def widget_fixture(path, signature=False):
    with pdf.open() as doc:
        page = doc.new_page()
        widget = pdf.Widget()
        widget.field_name = "sample"
        widget.rect = pdf.Rect(20, 100, 200, 150)
        if signature:
            widget.field_type = pdf.PDF_WIDGET_TYPE_SIGNATURE
        else:
            widget.field_type = pdf.PDF_WIDGET_TYPE_TEXT
            widget.field_value = "Only on first page"
        field = page.add_widget(widget)
        if signature:
            # Simulate signature presence, without asserting cryptographic validity.
            sig = doc.get_new_xref()
            doc.update_object(sig, "<< /Type /Sig /ByteRange [0 1 20 100] /Contents <abcd> >>")
            doc.xref_set_key(field.xref, "V", f"{sig} 0 R")
            doc.xref_set_key(doc.pdf_catalog(), "AcroForm", f"<< /Fields [{field.xref} 0 R] >>")
        doc.new_page()
        doc.save(path)


def test_signature_field_without_signature_flags_is_read_only(tmp_path):
    path = tmp_path / "signature-marker.pdf"
    widget_fixture(path, signature=True)
    reader = PdfReader(path, strict=True)
    assert reader.get_fields()["sample"]["/FT"] == "/Sig"
    assert "/SigFlags" not in reader.root_object["/AcroForm"]
    with closing(Session(path)) as session:
        assert session.reason
        with pytest.raises(ValueError):
            edit(session, "rotate", angle=90)
        with pytest.raises(ValueError):
            session.save(tmp_path / "unsigned.pdf", Event())


@pytest.mark.parametrize("operation", ["delete", "duplicate"])
def test_page_edits_cannot_leave_orphan_form_fields(tmp_path, operation):
    path = tmp_path / "interactive.pdf"
    widget_fixture(path)
    with closing(Session(path)) as session:
        if session.reason:
            with pytest.raises(ValueError):
                edit(session, operation)
            return
        edit(session, operation)
        dest = tmp_path / "changed.pdf"
        session.save(dest, Event())
    reader = PdfReader(dest, strict=True)
    form = reader.root_object.get("/AcroForm")
    fields = [] if not form else form.get_object().get("/Fields", [])
    widgets = [
        annotation.idnum
        for page in reader.pages
        for annotation in page.get("/Annots", [])
        if annotation.get_object()["/Subtype"] == "/Widget"
    ]
    assert set(widgets) == {field.idnum for field in fields}
    assert len(widgets) == (0 if operation == "delete" else 2)


def test_append_preserves_outline_or_reports_limitation(session, tmp_path):
    path = tmp_path / "chapter.pdf"
    with pdf.open() as doc:
        doc.new_page()
        doc.new_page()
        doc.set_toc([[1, "Chapter", 2]])
        doc.save(path)
    before = session.state()
    try:
        edit(session, "append", path=str(path))
    except ValueError as error:
        assert "bookmark" in str(error).lower() or "outline" in str(error).lower()
        assert session.state() == before
        return
    dest = tmp_path / "merged.pdf"
    session.save(dest, Event())
    reader = PdfReader(dest, strict=True)
    assert len(reader.pages) == before["count"] + 2
    assert len(reader.outline) == 1
    assert reader.outline[0].title == "Chapter"
    assert reader.get_destination_page_number(reader.outline[0]) == before["count"] + 1


def test_cancel_inside_last_native_edit_rolls_back(session, monkeypatch):
    cancel = Event()
    original = session._apply
    before = session.state()

    def cancel_before_commit(*args):
        original(*args)
        cancel.set()

    monkeypatch.setattr(session, "_apply", cancel_before_commit)
    with pytest.raises(InterruptedError):
        edit(session, "rotate", angle=90, cancel=cancel)
    assert session.state() == before
    assert session.doc[0].rotation == 0


def test_cancel_undo_to_initial_revision(session):
    before = edit(session, "rotate", angle=90)
    cancel = Event()
    cancel.set()
    with pytest.raises(InterruptedError):
        edit(session, "undo", cancel=cancel)
    assert session.state() == before
    assert session.doc[0].rotation == 90


def test_external_source_change_during_save_never_publishes(session, source, tmp_path, monkeypatch):
    before = edit(session, "rotate", angle=90)
    from core import snapshot

    original_save = snapshot.write
    dest = tmp_path / "stale.pdf"

    def conflicting_save(*args, **kwargs):
        original_save(*args, **kwargs)
        with source.open("ab") as stream:
            stream.write(b"\n% external change\n")

    monkeypatch.setattr(snapshot, "write", conflicting_save)
    with pytest.raises((RuntimeError, PermissionError)) as caught:
        session.save(dest, Event())
    assert isinstance(caught.value, PermissionError) or "changed" in str(caught.value)
    assert session.state() == before
    assert not dest.exists() and not list(tmp_path.glob(".pdf-work-*"))


def test_same_length_write_cannot_silently_change_replay(tmp_path):
    """A writer can flush new bytes before Windows refreshes the mtime."""
    path = tmp_path / "live.pdf"
    with pdf.open() as doc:
        doc.new_page().insert_text((40, 60), "Unique 1")
        doc.save(path)
    original = path.read_bytes()
    offset = original.lower().index(b"Unique 1".hex().encode())
    with closing(Session(path)) as session:
        assert "Unique 1" in session.doc[0].get_text()
        try:
            stream = path.open("r+b")
        except PermissionError:
            assert original == path.read_bytes()
        else:
            with stream:
                stream.seek(offset)
                stream.write(b"Unique 2".hex().encode())
                stream.flush()
                with pytest.raises(RuntimeError, match="changed"):
                    edit(session, "rotate", angle=90)
                assert not session.state()["dirty"]
    # A source lock must be released when the document closes.
    with path.open("r+b"):
        pass


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_highlight_geometry_on_cropped_rotated_page(tmp_path, angle):
    path = tmp_path / "cropped.pdf"
    dest = tmp_path / "highlighted.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=300, height=400)
        page.insert_text((80, 160), "Before library after")
        page.set_cropbox(pdf.Rect(30, 35, 290, 385))
        page.set_rotation(angle)
        doc.save(path)
    with closing(Session(path)) as session:
        data, _ = session.render(0, 1)
        rect = next(w[:4] for w in data["words"] if w[4] == "library")
        edit(session, "highlight", rects=[rect])
        session.save(dest, Event())
    reader = PdfReader(dest, strict=True)
    quad = reader.pages[0]["/Annots"][0].get_object()["/QuadPoints"]
    with pdfium.PdfDocument(dest) as independent:
        page = independent[0]
        text = page.get_textpage()
        start, length = text.search("library").get_next()
        for idx in range(start, start + length):
            left, bottom, right, top = text.get_charbox(idx)
            assert min(quad[::2]) <= left < right <= max(quad[::2])
            assert min(quad[1::2]) <= bottom < top <= max(quad[1::2])
        # Highlight end caps extend a few points beyond the selected word.
        visible = page.render(draw_annots=True)
        hidden = page.render(draw_annots=False)
        diff = ImageChops.difference(visible.to_pil(), hidden.to_pil())
        assert diff.getbbox() == pytest.approx(rect, abs=4)


def test_append_changed_before_redo_keeps_history(session, source, tmp_path):
    path = tmp_path / "extra.pdf"
    path.write_bytes(source.read_bytes())
    edit(session, "append", path=str(path))
    before = edit(session, "undo")
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed"):
        edit(session, "redo")
    assert session.state() == before
    assert len(session.doc) == 3


@pytest.mark.parametrize("start,end", [(a, b) for a in range(3) for b in range(3) if a != b])
def test_every_move_reopens_in_expected_order(session, start, end, tmp_path):
    expected = [1, 2, 3]
    expected.insert(end, expected.pop(start))
    edit(session, "move", start, target=end)
    dest = tmp_path / "moved.pdf"
    session.save(dest, Event())
    for page, number in zip(PdfReader(dest, strict=True).pages, expected, strict=True):
        assert f"Field report {number}" in page.extract_text()


def test_worker_failed_open_keeps_old_edits_and_pixel_framing(source, tmp_path):
    messages = iter(
        [
            {"action": "open", "path": str(source)},
            {"action": "edit", "kind": "rotate", "index": 0, "angle": 90},
            {"action": "open", "path": str(tmp_path / "missing.pdf")},
            {"action": "render", "index": 0, "zoom": 1},
            {"action": "stop"},
        ]
    )
    replies = []

    class Pipe:
        def recv_bytes(self):
            return json.dumps(next(messages)).encode()

        def send_bytes(self, value):
            replies.append(bytes(value))

        def close(self):
            pass

    run(Pipe(), Event())
    opened, rotated, failed, metadata, pixels = replies
    assert json.loads(opened)["data"]["count"] == 3
    assert json.loads(rotated)["data"]["dirty"]
    assert "error" in json.loads(failed)
    data = json.loads(metadata)["data"]
    assert data["rotation"] == 90
    assert len(pixels) == 3 * data["width"] * data["height"]
