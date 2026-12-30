"""Storage-backed OCR ranges, independent replay and bounded decoding."""

import zlib
from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest

from core.engine import Session
from core.ocr import OcrCancelled, overlay, word_store
from core.ocr.word_store import Words, convert, unpack
from core.recovery import _ops

from .targets import SAMPLES
from .test_overlay import scan_pdf
from .test_range import ignore, read_independent


@pytest.fixture
def scans(tmp_path):
    source = tmp_path / "pages.pdf"
    data, _ = scan_pdf(SAMPLES["eng"], angle=0)
    with pdf.open() as doc, pdf.open(stream=data, filetype="pdf") as page:
        for _ in range(8):
            doc.insert_pdf(page)
        doc.save(source)
    return source


def test_restore_correct_and_save(scans, tmp_path, monkeypatch):
    before = scans.read_bytes()
    cancel = Event()
    with closing(Session(scans)) as session:
        session.edit("ocr_range", 0, cancel, ignore, last=7, language="eng")
        layers = session.past[0]["layers"]
        assert all(isinstance(layer["words"], Words) for layer in layers)
        assert len({layer["words"].asset for layer in layers}) == 1
        decoded = _ops(session.past, decode=False)
        assert decoded[0]["layers"][2]["words"] == unpack(layers[2]["words"])
        assert isinstance(layers[2]["words"], Words)
        session.edit("correct_ocr", 2, cancel, ignore, changes=[dict(word=2, text="8034")])
    assert not list(tmp_path.rglob(".history-*"))
    monkeypatch.setattr(overlay, "recognize", lambda *a, **kw: pytest.fail("OCR ran again"))
    output = tmp_path / "verified.pdf"
    with closing(Session(scans)) as session:
        (record,) = session.journal.scan()
        session.recover(record["id"], cancel)
        assert isinstance(session.past[0]["layers"][0]["words"], Words)
        assert session.ocr_words(2)["words"][2]["text"] == "8034"
        session.edit("undo", 0, cancel, ignore)
        assert session.ocr_words(2)["words"][2]["text"] == "7821"
        session.edit("redo", 0, cancel, ignore)
        session.save(output, cancel)
    assert scans.read_bytes() == before
    for i, ((pixels, _), (final, text)) in enumerate(
        zip(read_independent(scans), read_independent(output), strict=True)
    ):
        assert pixels == final
        assert text == " ".join(SAMPLES["eng"]).replace("7821", "8034" if i == 2 else "7821")
    assert not list(tmp_path.rglob(".history-*"))
    assert not list(tmp_path.rglob("*.dpapi"))


def test_cancel_after_first_stored_page(scans, tmp_path):
    cancel = Event()
    with closing(Session(scans)) as session:

        def stop(done, total):
            if done == 1:
                cancel.set()

        with pytest.raises(OcrCancelled):
            session.edit("ocr_range", 0, cancel, stop, last=7, language="eng")
        assert not session.past and not session.future
        assert not list(tmp_path.rglob("*.dpapi"))
    assert not list(tmp_path.rglob(".history-*"))


@pytest.mark.parametrize("value", [-1, 1, 2**60])
def test_invalid_reference(value):
    with pytest.raises(ValueError, match="reference"):
        convert([dict(page=0, words=value)], [b"bad"], True)


@pytest.mark.parametrize(
    "raw",
    [b"bad", zlib.compress(b"[]"), zlib.compress(b"[{}]") + b"extra", zlib.compress(b"[{}]")[:-1]],
)
def test_invalid_payload(raw):
    with pytest.raises(ValueError):
        convert([dict(page=0, words=0)], [raw], True)


def test_direct_decode_limit(monkeypatch):
    raw = zlib.compress(b'[{"text":"abc"}]')
    assert convert([dict(page=0, words=0)], [raw], True) == [dict(page=0, words=[dict(text="abc")])]
    monkeypatch.setattr(word_store, "LIMIT", 5)
    with pytest.raises(ValueError):
        convert([dict(page=0, words=0)], [raw], True)


@pytest.mark.parametrize("kind", ["ocr", "ocr_range"])
def test_dense_single_page(kind, monkeypatch, tmp_path):
    from benchmarks.history_media import page_words

    source = tmp_path / "dense.pdf"
    with pdf.open() as doc:
        doc.new_page(width=600, height=800).draw_rect((10, 10, 560, 750))
        doc.save(source)
    words = page_words(0)
    monkeypatch.setattr(overlay, "prepare", lambda *a, **kw: words)
    with closing(Session(source)) as session:
        session.edit(
            kind, 0, Event(), ignore, language="eng", **({"last": 0} if kind == "ocr_range" else {})
        )
        op = session.past[0]
        layer = op if kind == "ocr" else op["layers"][0]
        assert isinstance(layer["words"], Words)
        assert unpack(layer["words"]) == words
    with closing(Session(source)) as session:
        (entry,) = session.journal.scan()
        session.recover(entry["id"], Event())
        assert [w["text"] for w in session.ocr_words(0)["words"]] == [w["text"] for w in words]
        session.save(tmp_path / "out.pdf", Event())


def test_mixed_checkpoint_branch_and_saved_baseline(scans, tmp_path):
    from tests.test_history_media import make_photo

    source = tmp_path / "combined.pdf"
    with pdf.open(scans) as doc:
        page = doc.new_page(width=256, height=256)
        pix = pdf.Pixmap(pdf.csRGB, 16, 16, bytes((70, 70, 70)) * 256, False)
        ref = page.insert_image(page.rect, pixmap=pix)
        doc.save(source)
    original = source.read_bytes()
    photo = tmp_path / "photo.png"
    raw = make_photo(photo)
    stop = Event()
    with closing(Session(source)) as session:
        session.edit("image", 8, stop, ignore, xref=ref, path=str(photo))
        photo.unlink()
        session.edit("ocr_range", 0, stop, ignore, last=7, language="eng")
        session.edit("correct_ocr", 3, stop, ignore, changes=[dict(word=2, text="8034")])
        session.edit("rotate", 4, stop, ignore, angle=90)
    with closing(Session(source)) as session:
        (entry,) = session.journal.scan()
        session.recover(entry["id"], stop)
        assert session.past[0]["image"].read() == raw
        assert isinstance(session.past[1]["layers"][0]["words"], Words)
        assert session.ocr_words(3)["words"][2]["text"] == "8034"
        assert session.doc[4].rotation == 90

        def jump(step):
            return session.edit(
                "restore_step", 0, stop, ignore, revision=session.revision, step=step
            )

        assert not jump(0)["dirty"]
        assert not session.doc[3].get_text()
        assert jump(4)["dirty"]
        session.save(tmp_path / "corrected.pdf", stop)
        assert jump(2)["dirty"]
        assert session.ocr_words(3)["words"][2]["text"] == "7821"
        assert not jump(4)["dirty"]
        assert jump(2)["dirty"]
        branched = session.edit("rotate", 4, stop, ignore, angle=180)
        assert branched["dirty"] and not branched["redo"]
    with closing(Session(source)) as session:
        (entry,) = session.journal.scan()
        session.recover(entry["id"], stop)
        assert session.ocr_words(3)["words"][2]["text"] == "7821"
        assert session.doc[4].rotation == 180
        assert session.past[0]["image"].read() == raw
        session.save(tmp_path / "branch.pdf", stop)
    assert source.read_bytes() == original
    assert not list(tmp_path.rglob(".history-*"))
    assert not list(tmp_path.rglob("*.dpapi"))


def test_inline_migration_and_failed_checkpoint(scans, tmp_path, monkeypatch):
    from core.history_media import MAGIC
    from core.recovery import Journal, RecoveryError
    from core.storage import identity

    stop = Event()
    with closing(Session(scans)) as session:
        session.edit("ocr_range", 0, stop, ignore, last=7, language="eng")
        inline = _ops(session.past, decode=False)
        session.journal.clear()
    with closing(Journal(scans, identity(scans))) as previous:
        previous.write(inline)
    (path,) = tmp_path.rglob("*.dpapi")
    old = path.read_bytes()
    assert not old.startswith(MAGIC)
    monkeypatch.setattr(
        overlay, "recognize", lambda *a, **kw: pytest.fail("unexpected recognition")
    )
    with closing(Session(scans)) as session:
        (entry,) = session.journal.scan()
        session.recover(entry["id"], stop)
        assert path.read_bytes() == old
        stored = session.past[0]["layers"][0]["words"]
        assert isinstance(stored, Words)
        with monkeypatch.context() as patch:
            from core import recovery

            def full(*args):
                raise OSError("no space")

            patch.setattr(recovery, "_atomic_write", full)
            with pytest.raises(RecoveryError):
                session.edit("rotate", 0, stop, ignore, angle=90)
            assert path.read_bytes() == old and session.doc[0].rotation == 0
        session.edit("rotate", 0, stop, ignore, angle=90)
        assert path.read_bytes().startswith(MAGIC)
    with closing(Journal(scans, identity(scans))) as journal:
        (entry,) = journal.scan()
        claimed = journal.claim(entry["id"])
        assert claimed[0] == inline[0] and claimed[1]["angle"] == 90
        journal.clear()


def test_packaged_ledger_oracle_reads_both_formats(tmp_path, monkeypatch):
    from benchmarks.ocr_range import generate
    from core.recovery import Journal
    from core.storage import identity
    from tests.frozen_recovery import checkpoint

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    source = tmp_path / "Recovery ledger.pdf"
    expected = generate(source)
    stamp = identity(source)
    with closing(Session(source)) as session:
        session.edit("ocr_range", 0, Event(), ignore, last=8, language="eng")
        snapshot = checkpoint(source, stamp, expected, active=True)
        assert snapshot["format"] == 3
        inline = _ops(session.past, decode=False)
    assert checkpoint(source, stamp, expected, active=False) == snapshot
    with closing(Session(source)) as session:
        (entry,) = session.journal.scan()
        session.recover(entry["id"], Event())
        assert checkpoint(source, stamp, expected, active=True) == snapshot
        session.journal.clear()
    with closing(Journal(source, stamp)) as journal:
        journal.write(inline)
        assert checkpoint(source, stamp, expected, active=True)["format"] == 1
        journal.clear()
