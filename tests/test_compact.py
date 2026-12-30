"""Protect the displayed PDF, journal and destination during Compress PDF."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest

from benchmarks.compact import compare, generate
from core import compact, snapshot, storage
from core.engine import Session
from core.export import execute


def quiet(*_):
    pass


def run(session, target, *, progress=quiet, activity=None, cancel=None):
    return execute(
        "compact",
        session,
        cancel or Event(),
        progress,
        path=str(target),
        revision=session.revision,
        pdf_activity=activity,
    )


@pytest.mark.parametrize("fallback", [False, True])
def test_keep_live_document_and_discard_larger_attempt(tmp_path, monkeypatch, fallback):
    if fallback:
        monkeypatch.setattr(storage, "_protected_staging", lambda _: False)
    src = generate(tmp_path)
    dst = tmp_path / "Résumé.pdf"
    original = src.read_bytes()
    progress, activity = [], []
    with closing(Session(src)) as session:
        old = session.doc
        status = session.state()
        report = run(
            session,
            dst,
            progress=lambda *p: progress.append(p),
            activity=lambda *p: activity.append(p),
        )
        assert report == dict(original=len(original), written=dst.stat().st_size)
        assert 0 < report["written"] < report["original"]
        assert progress and progress[-1][0] == progress[-1][1]
        assert activity[0][0] == "write" and activity[0][1] > 0 and not activity[0][2]
        assert status == session.state() and session.doc is old and not old.is_dirty
        assert not session.journal.scan()
    compare(src, dst)
    second = tmp_path / "Already packed.pdf"
    with closing(Session(dst)) as session:
        assert run(session, second) == dict(original=dst.stat().st_size, written=0)
    assert not second.exists() and not list(tmp_path.glob(".pdf-work-*"))
    assert src.read_bytes() == original


@pytest.mark.parametrize("when", ["before", "write", "check", "last"])
def test_cancel_and_retry(tmp_path, when):
    src = generate(tmp_path)
    target = tmp_path / "Smaller.pdf"
    cancel = Event()
    if when == "before":
        cancel.set()

    def wrote(*_):
        if when == "write":
            cancel.set()

    def checked(done, total):
        if when == "check" or (when == "last" and done == total):
            cancel.set()

    with closing(Session(src)) as session:
        with pytest.raises(InterruptedError):
            run(session, target, cancel=cancel, activity=wrote, progress=checked)
        assert cancel.is_set()
        assert not target.exists() and not list(tmp_path.glob(".pdf-work-*"))
        assert not session.doc.is_dirty and not session.past
        run(session, target)
        compare(src, target)


def test_never_change_prior_entries_or_undo_branch(tmp_path):
    src = generate(tmp_path)
    out = tmp_path / "New file.pdf"
    with closing(Session(src)) as session:
        session.edit("rotate", 0, Event(), quiet, angle=90)
        [item] = tmp_path.rglob("*.dpapi")
        payload = item.read_bytes()
        with pytest.raises(ValueError, match="Save a copy"):
            run(session, out)
        assert not out.exists() and item.read_bytes() == payload
        assert session.doc[0].rotation == 90
        session.save(tmp_path / "Saved.pdf", Event())
        with pytest.raises(ValueError, match="Save a copy"):
            run(session, out)
        session.edit("undo", 0, Event(), quiet)
        before = session.state()
        run(session, out)
        assert session.state() == before and before["redo"]
        session.edit("redo", 0, Event(), quiet)
        assert session.doc[0].rotation == 90
    compare(src, out)


def test_bad_request(session, tmp_path, monkeypatch):
    target = tmp_path / "Result.pdf"
    with pytest.raises(ValueError, match="filename"):
        run(session, target.with_suffix(".txt"))
    for stale in (False, -1, 1, None):
        with pytest.raises(ValueError, match="changed"):
            compact.save(session, Event(), quiet, revision=stale, path=target)
    for attr, value in (("reason", "Protected"), ("authenticated", True)):
        with monkeypatch.context() as patch:
            patch.setattr(session, attr, value)
            with pytest.raises(ValueError):
                run(session, target)
    assert not target.exists() and not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize(
    "when", ["original", "occupied", "race", "source", "disk", "write", "metadata", "pixels"]
)
def test_fault_withdrawal(tmp_path, monkeypatch, when):
    src = generate(tmp_path)
    preserved = src.read_bytes()
    target = src if when == "original" else tmp_path / "Candidate.pdf"
    if when == "occupied":
        target.write_bytes(b"keep me")

    def activity(*_):
        if when == "race" and not target.exists():
            target.write_bytes(b"keep me")
        if when == "disk":
            raise OSError("Disk full")

    write = snapshot.compress

    def change(document, output, cancel, wrote, **options):
        if when == "write":
            write(document, output, cancel, wrote, **options)
            raise OSError("Failed write")
        if when == "metadata":
            document.set_metadata({"author": "Different"})
        if when == "pixels":
            image = document[0].get_images()[0][0]
            document.xref_set_key(image, "Decode", "[1 0 1 0 1 0]")
        write(document, output, cancel, wrote, **options)

    with closing(Session(src)) as session:

        def check(done, total):
            if when == "source" and done == total:
                monkeypatch.setattr(
                    session,
                    "unchanged",
                    lambda: (_ for _ in ()).throw(RuntimeError("Source changed")),
                )

        monkeypatch.setattr(snapshot, "compress", change)
        exc = {
            "source": RuntimeError,
            "disk": OSError,
            "write": OSError,
            "metadata": ValueError,
            "pixels": ValueError,
        }.get(when, FileExistsError)
        with pytest.raises(exc):
            run(session, target, activity=activity, progress=check)
        assert not session.past and not session.doc.is_dirty
    if when in ("occupied", "race"):
        assert target.read_bytes() == b"keep me"
    elif when != "original":
        assert not target.exists()
    assert preserved == src.read_bytes()
    assert not list(tmp_path.glob(".pdf-work-*"))


def test_real_form_refused(tmp_path):
    src = tmp_path / "Form.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        widget = pdf.Widget()
        widget.field_name = "Location"
        widget.field_type = pdf.PDF_WIDGET_TYPE_TEXT
        widget.rect = pdf.Rect(20, 20, 200, 70)
        page.add_widget(widget)
        doc.save(src)
    target = tmp_path / "Form smaller.pdf"
    with closing(Session(src)) as session:
        with pytest.raises(ValueError, match="Forms"):
            run(session, target)
    assert not target.exists()


@pytest.mark.parametrize("version", [b"1.0", b"1.1", b"1.2", b"1.4", b"1.5", b"1.7", b"2.0"])
def test_filter_and_object_stream_version_boundaries(tmp_path, version):
    src, dst = tmp_path / "Version.pdf", tmp_path / "Compressed.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        ref = doc.get_new_xref()
        doc.update_object(ref, "<<>>")
        doc.update_stream(ref, b"q Q\n" * 3000, compress=False)
        page.set_contents(ref)
        raw = doc.tobytes(no_new_id=True)
    assert raw.startswith(b"%PDF-1.7")
    src.write_bytes(raw.replace(b"%PDF-1.7", b"%PDF-" + version, 1))
    with closing(Session(src)) as session:
        if version < b"1.2" or version > b"1.7":
            with pytest.raises(ValueError, match="1.2 through 1.7"):
                run(session, dst)
            assert not dst.exists()
            return
        run(session, dst)
    payload = dst.read_bytes()
    assert payload.startswith(b"%PDF-" + version)
    assert b"/FlateDecode" in payload
    assert (b"/ObjStm" in payload) == (version >= b"1.5")


def test_single_stream_budget_is_not_a_file_size_limit(tmp_path, monkeypatch):
    src = generate(tmp_path)
    target = tmp_path / "Result.pdf"
    with closing(Session(src)) as session:
        monkeypatch.setattr(compact, "_MAX_STREAM", 1 << 20)
        with pytest.raises(ValueError, match="single PDF stream"):
            run(session, target)
        assert not target.exists() and not list(tmp_path.glob(".pdf-work-*"))
        monkeypatch.setattr(compact, "_MAX_STREAM", 1080 * 1440 * 3)
        assert session.stamp[2] > compact._MAX_STREAM
        assert run(session, target)["written"] > 0
    compare(src, target)
