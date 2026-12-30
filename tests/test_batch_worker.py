"""Real isolated workers for one batch item, using synthetic documents only."""

import os
import signal
from contextlib import closing
from pathlib import Path
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader

from core import batch_worker as batch
from core.engine import Session
from core.translation import available
from tests.ocr.targets import SAMPLES
from tests.ocr.test_overlay import scan_pdf
from tests.test_password_worker import specimen

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows document workers")


@pytest.fixture
def workers(monkeypatch):
    original = batch.DocumentWorker
    started = []

    def launch(**kwargs):
        worker = original(**kwargs)
        started.append(worker)
        return worker

    monkeypatch.setattr(batch, "DocumentWorker", launch)
    yield started
    assert all(worker.closed for worker in started)


def test_text_uses_distinct_workers_and_keeps_source(source, tmp_path, workers):
    original = source.read_bytes()
    for i in range(2):
        target = tmp_path / f"notes-{i}.txt"
        updates = []
        result = batch.process(source, target, "text", Event(), lambda *args: updates.append(args))
        assert result == dict(pages=3)
        assert updates[0] == (0, 3)
        pages = target.read_text(encoding="utf-8").split("\f")
        assert len(pages) == 3
        assert all(f"Field report {n}" in text for n, text in enumerate(pages, 1))
        assert source.read_bytes() == original
    assert len(workers) == 2 and workers[0] is not workers[1]


@pytest.mark.skipif(not available("en-es"), reason="Optional offline translation pack")
def test_bilingual_export(source, tmp_path, workers):
    target = tmp_path / "revisión.html"
    updates = []
    assert batch.process(source, target, "translate", Event(), lambda *p: updates.append(p)) == {
        "pages": 3
    }
    text = target.read_text(encoding="utf-8")
    assert "Field report 1" in text and "biblioteca" in text.casefold()
    assert text.count("<section") == 3 and updates[-1] == (3, 3)
    assert len(workers) == 1


@pytest.mark.skipif(not available("en-es"), reason="Optional offline translation pack")
def test_cancellation_while_translation_is_in_progress(source, tmp_path, workers):
    target = tmp_path / "review.html"
    cancel = Event()
    before = source.read_bytes()

    def stop(done, total):
        if done == 1:
            cancel.set()

    with pytest.raises(batch.BatchError) as exc:
        batch.process(source, target, "translate", cancel, stop)
    assert exc.value.code == "cancelled"
    assert not target.exists() and not list(tmp_path.glob(".pdf-work-*"))
    assert source.read_bytes() == before and workers[0].closed


@pytest.mark.parametrize("cancel_after_edit", [True, False])
def test_ocr_profile_and_early_cancel(tmp_path, workers, monkeypatch, cancel_after_edit):
    source = tmp_path / "scan.pdf"
    target = tmp_path / "indexed.pdf"
    raw, _ = scan_pdf(SAMPLES["eng"])
    source.write_bytes(raw)
    home = os.environ["LOCALAPPDATA"]
    cancel = Event()
    profiles = []
    original = batch.TemporaryDirectory

    def isolated(**kwargs):
        folder = original(**kwargs)
        profiles.append(Path(folder.name))
        return folder

    monkeypatch.setattr(batch, "TemporaryDirectory", isolated)

    def progress(done, total):
        assert os.environ["LOCALAPPDATA"] == home
        if done == total and cancel_after_edit:
            cancel.set()

    if cancel_after_edit:
        with pytest.raises(batch.BatchError) as exc:
            batch.process(source, target, "ocr", cancel, progress)
        assert exc.value.code == "cancelled" and not target.exists()
    else:
        assert batch.process(source, target, "ocr", cancel, progress) == dict(pages=1, recognized=1)
        with closing(PdfReader(target, strict=True)) as doc:
            assert " ".join(doc.pages[0].extract_text().split()) == " ".join(SAMPLES["eng"])
    assert os.environ["LOCALAPPDATA"] == home
    assert len(profiles) == 1 and not profiles[0].exists()
    assert len(workers) == 1 and not list(tmp_path.rglob("*.dpapi"))
    assert source.read_bytes() == raw


def test_ocr_interrupted_after_private_checkpoint(tmp_path, monkeypatch, workers):
    source = tmp_path / "scan.pdf"
    source.write_bytes(scan_pdf(SAMPLES["eng"])[0])
    target = tmp_path / "copy.pdf"
    cancel = Event()
    original = batch._request
    observed = []

    def interrupt(*args, **kwargs):
        data = original(*args, **kwargs)
        if "ocr_report" in data:
            observed.extend(tmp_path.rglob("*.dpapi"))
            cancel.set()
        return data

    monkeypatch.setattr(batch, "_request", interrupt)
    with pytest.raises(batch.BatchError) as exc:
        batch.process(source, target, "ocr", cancel, None)
    assert exc.value.code == "cancelled" and not target.exists()
    assert len(observed) == 1 and observed[0].relative_to(tmp_path).parts[0].startswith(
        "batch-ocr-"
    )
    assert list(tmp_path.iterdir()) == [source]


@pytest.mark.parametrize("recognized", [[True], [0], [1, 1], [3]])
def test_invalid_recognition_report_cannot_authorize_save(recognized):
    report = dict(recognized=recognized, existing=[2], blank=[])
    with pytest.raises(batch.BatchError):
        batch._recognized(dict(ocr_report=report, dirty=True, count=2), 2)


@pytest.mark.parametrize(
    "mixed,unknown", [([True], []), ([1], []), ([2, 2], []), ([2], [2]), ([], [3]), ("2", [])]
)
def test_warning_must_identify_distinct_skipped_pages(mixed, unknown):
    report = dict(recognized=[1], existing=[2], blank=[3], mixed=mixed, unclassified=unknown)
    with pytest.raises(batch.BatchError):
        batch._recognized(dict(ocr_report=report, dirty=True, count=3), 3)


def test_ocr_searchable_input_and_unrelated_user_checkpoint(source, tmp_path):
    target = tmp_path / "copy.pdf"
    other = tmp_path / "other.pdf"
    other.write_bytes(source.read_bytes())
    with closing(Session(other)) as user:
        user.edit("rotate", 0, Event(), None, angle=90)
        (journal,) = tmp_path.rglob("*.dpapi")
        original = journal.read_bytes()
        assert batch.process(source, target, "ocr", Event(), None) == dict(pages=3, recognized=0)
        assert journal.read_bytes() == original and list(tmp_path.rglob("*.dpapi")) == [journal]
        assert target.is_file()


@pytest.mark.parametrize(
    "operation,suffix", [("ocr", "pdf"), ("text", "txt"), ("translate", "html")]
)
def test_skip_active_and_abandoned_recovery(source, tmp_path, operation, suffix, workers):
    target = tmp_path / f"copy.{suffix}"

    def check():
        with pytest.raises(batch.BatchError) as exc:
            batch.process(source, target, operation, Event(), None)
        assert exc.value.code == "recovery"
        assert journal.read_bytes() == original and not target.exists()

    with closing(Session(source)) as user:
        user.edit("rotate", 0, Event(), None, angle=90)
        (journal,) = tmp_path.rglob("*.dpapi")
        original = journal.read_bytes()
        check()
    check()
    assert not workers


def test_hardlinked_source_cannot_bypass_recovery(source, tmp_path, workers):
    alias = tmp_path / "alternate.pdf"
    alias.hardlink_to(source)
    target = tmp_path / "out.txt"
    with closing(Session(source)) as user:
        user.edit("rotate", 0, Event(), None, angle=90)
        (journal,) = tmp_path.rglob("*.dpapi")
        original = journal.read_bytes()
        with pytest.raises(batch.BatchError) as exc:
            batch.process(alias, target, "text", Event(), None)
        assert exc.value.code == "recovery" and not workers
        assert journal.read_bytes() == original and not target.exists()


@pytest.mark.parametrize("operation,extension", [("text", "txt"), ("translate", "html")])
def test_checkpoint_created_during_export_requires_review(source, tmp_path, operation, extension):
    if operation == "translate" and not available("en-es"):
        pytest.skip("Optional offline translation pack")
    target = tmp_path / f"review.{extension}"
    original = source.read_bytes()
    records = {}
    with closing(Session(source)) as user:

        def new_edit(done, total):
            if done == 1:
                user.edit("rotate", 0, Event(), None, angle=90)
                (journal,) = tmp_path.rglob("*.dpapi")
                records[journal] = journal.read_bytes()

        with pytest.raises(batch.BatchError) as exc:
            batch.process(source, target, operation, Event(), new_edit)
        assert exc.value.code == "review"
        assert len(records) == 1 and all(p.read_bytes() == data for p, data in records.items())
        assert "Field report" in target.read_text(encoding="utf-8")
    assert source.read_bytes() == original


def _probe_child(pipe, cancel, discarded):
    import ctypes
    import msvcrt
    import sys
    from ctypes import wintypes

    def check(connection, *_args):
        get_handle = ctypes.WinDLL("kernel32").GetStdHandle
        get_handle.argtypes = (wintypes.DWORD,)
        get_handle.restype = wintypes.HANDLE
        checks = [
            signal.getsignal(signal.SIGINT) == signal.SIG_IGN,
            sys.stdout.name == sys.stderr.name == os.devnull,
            get_handle(-11) == msvcrt.get_osfhandle(1),
            get_handle(-12) == msvcrt.get_osfhandle(2),
        ]
        connection.send_bytes(bytes(checks))

    batch.run = check
    batch._batch_child(None, pipe, cancel, discarded)


def test_child_owns_private_output_handles_and_ignores_ctrl_c():
    parent = signal.getsignal(signal.SIGINT)
    with closing(batch.DocumentWorker(target=_probe_child)) as worker:
        assert worker.pipe.poll(15)
        assert worker.pipe.recv_bytes(4) == bytes([1] * 4)
    assert signal.getsignal(signal.SIGINT) == parent


def test_password_restricted_and_malformed_input(tmp_path, workers):
    secret, _, _ = specimen(tmp_path)
    forms = tmp_path / "forms.pdf"
    with pdf.open() as doc:
        doc.new_page()
        doc.xref_set_key(doc.pdf_catalog(), "AcroForm", "<</Fields []>>")
        doc.save(forms)
    broken = tmp_path / "confidential payroll.pdf"
    broken.write_bytes(b"Private text")
    target = tmp_path / "list.txt"
    for source, code in [(secret, "protected"), (forms, "restricted"), (broken, "failed")]:
        with pytest.raises(batch.BatchError) as exc:
            batch.process(source, target, "text", Event(), None)
        assert exc.value.code == code
        assert source.name not in str(exc.value) and "Private text" not in str(exc.value)
        assert exc.value.__context__ is None and not target.exists()
    assert len(workers) == 3


def test_validate_requests_and_occupied_destination_before_spawn(source, tmp_path, workers):
    for operation, suffix, options in [
        ("ocr", "pdf", {"language": "eng+eng"}),
        ("ocr", "pdf", {"language": "unknown"}),
        ("translate", "html", {"pair": "xx"}),
        ("text", "pdf", {}),
        ("unknown", "txt", {}),
    ]:
        with pytest.raises(batch.BatchError) as exc:
            batch.process(source, tmp_path / f"new.{suffix}", operation, Event(), None, **options)
        assert exc.value.code == "invalid"
    raw = source.read_bytes()
    with pytest.raises(batch.BatchError) as exc:
        batch.process(source, source, "ocr", Event(), None)
    assert exc.value.code == "occupied" and source.read_bytes() == raw
    cancel = Event()
    cancel.set()
    with pytest.raises(batch.BatchError) as exc:
        batch.process(source, tmp_path / "out.txt", "text", cancel, None)
    assert exc.value.code == "cancelled" and not workers


def test_late_cancellation_after_publication(source, tmp_path, monkeypatch, workers):
    target = tmp_path / "notes.txt"
    cancel = Event()
    original = batch._request

    def late(*args, **kwargs):
        data = original(*args, **kwargs)
        if target.is_file():
            cancel.set()
        return data

    monkeypatch.setattr(batch, "_request", late)
    assert batch.process(source, target, "text", cancel, None) == dict(pages=3)
    assert cancel.is_set() and target.is_file() and len(workers) == 1


def test_destination_race_and_lost_receipt(source, tmp_path, workers, monkeypatch):
    target = tmp_path / "raced.txt"
    with pytest.raises(batch.BatchError) as exc:
        batch.process(source, target, "text", Event(), lambda *_: target.write_bytes(b"existing"))
    assert exc.value.code == "occupied" and target.read_bytes() == b"existing"
    target = tmp_path / "published.txt"
    original = batch._request

    def lost(*args, **kwargs):
        data = original(*args, **kwargs)
        if target.is_file():
            raise EOFError(str(target))
        return data

    monkeypatch.setattr(batch, "_request", lost)
    with pytest.raises(batch.BatchError) as exc:
        batch.process(source, target, "text", Event(), None)
    assert exc.value.code == "unconfirmed" and target.name not in str(exc.value)
    assert "Field report" in target.read_text(encoding="utf-8")
