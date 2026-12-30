"""Single export interruption checks with one disposable worker each."""

import multiprocessing
import os
from contextlib import closing
from pathlib import Path
from threading import Event

import pymupdf as pdf
import pytest

from core import storage
from core.engine import Session
from core.export import execute
from core.translation import TranslatedPage, export_html

FORMATS = ("pdf", "txt", "json", "html", "png", "jpeg", "webp", "tiff", "docx")


def export(session, dest, cancel):
    fmt = dest.suffix[1:]
    if fmt == "html":
        pages = [
            TranslatedPage(1, "Example <doc>", "Ejemplo <doc>", ()),
            TranslatedPage(2, "Page 2", "Página 2", ()),
        ]
        return export_html(dest, pages, cancel=cancel)
    return execute(
        "export",
        session,
        cancel,
        lambda *_: None,
        path=dest,
        fmt=fmt,
        first=0,
        last=1 if fmt in ("png", "jpeg", "webp") else 2,
    )


def _pause(source, dest, phase, pipe):
    os.environ["LOCALAPPDATA"] = str(source.parent)

    def stop():
        pipe.send_bytes(phase.encode())
        if not pipe.poll(20):
            os._exit(91)
        os._exit(92)

    real = os.link

    def link(staged, final, *args, **kwargs):
        if Path(final) == dest:
            if phase == "before":
                stop()
            real(staged, final, *args, **kwargs)
            if phase == "after":
                stop()
        else:
            return real(staged, final, *args, **kwargs)

    os.link = link
    if phase == "partial":
        with storage.publish_export(dest, lambda: None) as output:
            output.write(b"Unpublished synthetic export\n" * 100)
            output.flush()
            stop()
    else:
        with closing(Session(source)) as session:
            export(session, dest, Event())
    raise AssertionError("Export missed the expected barrier")


@pytest.mark.parametrize(
    "phase,fmt",
    [("partial", "txt")] + [(phase, fmt) for phase in ("before", "after") for fmt in FORMATS],
)
def test_killed_export_worker(source, tmp_path, phase, fmt):
    if not storage._protected_staging(tmp_path):
        pytest.skip("Requires fixed NTFS for delete-on-close")
    dest = tmp_path / ("checked." + fmt)
    original = source.read_bytes()
    context = multiprocessing.get_context("spawn")
    parent, remote = context.Pipe()
    child = context.Process(target=_pause, args=(source, dest, phase, remote))
    child.start()
    remote.close()
    try:
        assert parent.poll(20) and parent.recv_bytes() == phase.encode()
        (staged,) = tmp_path.glob(".pdf-work-*/*")
        assert staged.stat().st_size > 0
        assert (dest in tmp_path.iterdir()) == (phase == "after")
        child.kill()
        child.join(10)
        assert child.exitcode not in (None, 0, 91, 92)
    finally:
        parent.close()
        if child.is_alive():
            child.kill()
            child.join(5)
        child.close()
    assert not [p for p in tmp_path.rglob("*") if p.is_file() and p not in (source, dest)]
    assert dest.exists() == (phase == "after")
    if dest.exists():
        reference = tmp_path / ("reference." + fmt)
        with closing(Session(source)) as session:
            export(session, reference, Event())
        if fmt == "pdf":
            # Independent saves may generate different trailer IDs.
            from pypdf import PdfReader

            def pages(path):
                return [p.extract_text() for p in PdfReader(path, strict=True).pages]

            assert pages(dest) == pages(reference) == pages(source)[:2]
        else:
            assert dest.read_bytes() == reference.read_bytes()
        assert dest.stat().st_nlink == 1
    assert source.read_bytes() == original


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("native", [False, True], ids=["fallback", "protected"])
@pytest.mark.parametrize("fault", ["cancel", "race", "disk", "occupied"])
def test_export_final_flush(session, source, tmp_path, monkeypatch, fmt, native, fault):
    if native and not storage._protected_staging(tmp_path):
        pytest.skip("Requires fixed NTFS")
    if not native:
        monkeypatch.setattr(storage, "_protected_staging", lambda _: False)
    dest = tmp_path / ("checked." + fmt)
    original, before, cancel = source.read_bytes(), session.state(), Event()
    real = os.fsync
    if fault == "occupied":
        dest.write_bytes(b"other writer")

    def interfere(fd):
        if fault == "disk":
            raise OSError("No space")
        real(fd)
        if fault == "cancel":
            cancel.set()
        elif fault == "race":
            with dest.open("xb") as competing:
                competing.write(b"other writer")
        else:
            pytest.fail("Wrote despite a pre-existing target")

    monkeypatch.setattr(os, "fsync", interfere)
    expected = {"cancel": InterruptedError, "disk": OSError}.get(fault, FileExistsError)
    with pytest.raises(expected):
        export(session, dest, cancel)
    if fault in ("race", "occupied"):
        assert dest.read_bytes() == b"other writer"
    else:
        assert not dest.exists()
    assert session.state() == before and source.read_bytes() == original
    assert not list(tmp_path.glob(".pdf-work-*"))


def test_one_blank_page_allows_empty_text(tmp_path):
    source, target = tmp_path / "blank.pdf", tmp_path / "blank.txt"
    with pdf.open() as doc:
        doc.new_page()
        doc.save(source)
    with closing(Session(source)) as session:
        execute(
            "export", session, Event(), lambda *_: None, first=0, last=1, fmt="txt", path=target
        )
    assert target.read_bytes() == b""


@pytest.mark.parametrize("fmt", ["png", "jpeg"])
def test_image_export_unchanged_from_mupdf_path_encoder(tmp_path, session, fmt):
    direct = tmp_path / ("direct." + fmt)
    staged = tmp_path / ("staged." + fmt)
    session.doc[0].get_pixmap(matrix=pdf.Matrix(2, 2)).save(str(direct), output=fmt)
    export(session, staged, Event())
    assert staged.read_bytes() == direct.read_bytes()


@pytest.mark.parametrize("fmt", ["png", "jpeg"])
@pytest.mark.parametrize("fault", ["cancel", "short", "disk"])
def test_pixmap_callback_failure(tmp_path, session, fmt, fault):
    from core.export import _write_image

    target = tmp_path / ("interrupted." + fmt)
    pix = session.doc[0].get_pixmap()
    cancel = Event()

    def bad_write(data):
        if fault == "disk":
            raise OSError("No space left")
        if fault == "short":
            return len(data) - 1
        raise AssertionError("Write after cancellation")

    if fault == "cancel":
        cancel.set()
    with pytest.raises(InterruptedError if fault == "cancel" else OSError):
        with storage.publish_export(target, lambda: None) as stream:
            stream.write = bad_write
            _write_image(pix, fmt, stream, cancel)
    assert not target.exists() and not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize("fmt", FORMATS)
def test_source_check_after_export_flush(tmp_path, session, monkeypatch, fmt):
    from core import translation

    output = tmp_path / ("checked." + fmt)
    flushed = False
    original_fsync, original_check = os.fsync, session.unchanged

    def flush(fd):
        nonlocal flushed
        original_fsync(fd)
        flushed = True

    def check():
        if flushed:
            raise ValueError("changed after flush")
        original_check()

    def synthetic(pages, pair, **options):
        for number, source in pages:
            yield TranslatedPage(number, source, "Ejemplo", ())

    monkeypatch.setattr(os, "fsync", flush)
    monkeypatch.setattr(session, "unchanged", check)
    monkeypatch.setattr(translation, "translate_pages", synthetic)
    with pytest.raises(ValueError, match="changed after flush"):
        if fmt == "html":
            execute(
                "bilingual",
                session,
                Event(),
                lambda *_: None,
                path=output,
                first=0,
                last=1,
                pair="en-es",
            )
        else:
            export(session, output, Event())
    assert not output.exists() and not list(tmp_path.glob(".pdf-work-*"))


def test_export_link_failure_does_not_retry(tmp_path, session, monkeypatch):
    if not storage._protected_staging(tmp_path):
        pytest.skip("Requires fixed NTFS")
    path = tmp_path / "stopped.txt"
    attempts = []

    def fail(src, dst):
        attempts.append(dst)
        raise PermissionError("Link rejected")

    monkeypatch.setattr(os, "link", fail)
    with pytest.raises(PermissionError, match="Link rejected"):
        export(session, path, Event())
    assert attempts == [path]
    assert not path.exists() and not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize("fmt", ["png", "jpeg", "webp"])
def test_refuse_silent_page_loss(session, tmp_path, fmt):
    output = tmp_path / ("range." + fmt)
    with pytest.raises(ValueError, match="one page"):
        execute("export", session, Event(), print, path=output, fmt=fmt, first=0, last=3)
    assert not output.exists() and not list(tmp_path.glob(".pdf-work-*"))


def test_report_finalizer_cannot_fail_after_publication(tmp_path):
    class Producer:
        def __init__(self):
            self.source = iter([TranslatedPage(1, "Example", "Ejemplo", ())])
            self.closed = 0

        def __iter__(self):
            return self

        def __next__(self):
            return next(self.source)

        def close(self):
            self.closed += 1
            raise RuntimeError("Final check failed")

    output = tmp_path / "report.html"
    source = Producer()
    with pytest.raises(RuntimeError, match="Final check failed"):
        export_html(output, source)
    assert source.closed == 1
    assert not output.exists() and not list(tmp_path.glob(".pdf-work-*"))
