"""Receipts describe the bytes the worker published from its held stream."""

import os
from hashlib import sha256
from threading import Event
from time import monotonic, sleep

import pymupdf as pdf
import pytest

from core import batch_worker as batch
from core import storage
from core.translation import available
from tests.ocr.targets import SAMPLES
from tests.ocr.test_overlay import scan_pdf

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Protected Windows publication")


@pytest.mark.parametrize(
    "operation,suffix", [("text", "txt"), ("translate", "html"), ("ocr", "pdf")]
)
def test_worker_digest_matches_published_bytes(source, tmp_path, operation, suffix):
    if operation == "translate" and not available("en-es"):
        pytest.skip("Optional offline translation pack")
    if operation == "ocr":
        source = tmp_path / "scan.pdf"
        source.write_bytes(scan_pdf(SAMPLES["eng"])[0])
    original = source.read_bytes()
    target = tmp_path / f"review.{suffix}"
    result = batch.process(source, target, operation, Event(), None, receipt=True)
    assert result.pop("output_sha256") == sha256(target.read_bytes()).hexdigest()
    assert result == (dict(pages=1, recognized=1) if operation == "ocr" else dict(pages=3))
    assert source.read_bytes() == original


def test_empty_text_export_has_a_receipt(tmp_path):
    source, target = tmp_path / "blank.pdf", tmp_path / "blank.txt"
    with pdf.open() as doc:
        doc.new_page()
        doc.save(source)
    result = batch.process(source, target, "text", Event(), None, receipt=True)
    assert target.read_bytes() == b""
    assert result == dict(pages=1, output_sha256=sha256(b"").hexdigest())


def test_receipt_is_from_staging_even_if_output_changes_before_return(
    source, tmp_path, monkeypatch
):
    target = tmp_path / "changed.txt"
    original = batch._request
    published = []

    def replace_after_reply(*args, **kwargs):
        reply = original(*args, **kwargs)
        if target.is_file():
            published.append(target.read_bytes())
            target.write_bytes(b"new contents")
        return reply

    monkeypatch.setattr(batch, "_request", replace_after_reply)
    result = batch.process(source, target, "text", Event(), None, receipt=True)
    assert len(published) == 1 and b"Field report" in published[0]
    assert result["output_sha256"] == sha256(published[0]).hexdigest()
    assert result["output_sha256"] != sha256(target.read_bytes()).hexdigest()


@pytest.mark.parametrize("bad", [None, "A" * 64, "a" * 63, 1])
def test_invalid_reply_never_reconstructed_from_output(source, tmp_path, monkeypatch, bad):
    target = tmp_path / "receipt.txt"
    original = batch._request

    def invalid(*args, **kwargs):
        reply = original(*args, **kwargs)
        if target.is_file():
            reply["output_sha256"] = bad
        return reply

    monkeypatch.setattr(batch, "_request", invalid)
    with pytest.raises(batch.BatchError) as exc:
        batch.process(source, target, "text", Event(), None, receipt=True)
    assert exc.value.code == "unconfirmed" and target.is_file()


def test_cancel_between_chunks_removes_staged_output(tmp_path):
    target = tmp_path / "long.txt"

    class CancelAfterChunk:
        checks = 0

        def is_set(self):
            self.checks += 1
            return self.checks > 1

    cancel = CancelAfterChunk()
    with pytest.raises(InterruptedError), storage.publication_receipt(target, cancel) as receipt:
        with storage.publish_text(target, lambda: None) as stream:
            stream.write("X" * (2 << 20))
    assert cancel.checks == 2 and receipt == {}
    assert not list(tmp_path.iterdir())


def _pause_hash(pipe, cancel, discarded):
    # Hold a real text export between reads until the parent sends cancellation.
    digest = storage._receipt_digest

    def pause(file, flag):
        class Paused:
            def is_set(self):
                if file.tell():
                    pipe.send_bytes(b'{"progress":[2,3]}')
                    deadline = monotonic() + 3
                    while not flag.is_set() and monotonic() < deadline:
                        sleep(0.01)
                return flag.is_set()

        return digest(file, Paused())

    storage._receipt_digest = pause
    batch._batch_child(None, pipe, cancel, discarded)


def test_parent_cancels_real_export_during_hash(source, tmp_path, monkeypatch):
    target = tmp_path / "cancel.txt"
    cancel = Event()
    worker = batch.DocumentWorker
    monkeypatch.setattr(batch, "DocumentWorker", lambda **kwargs: worker(target=_pause_hash))

    def progress(done, total):
        if done == 2:
            cancel.set()

    with pytest.raises(batch.BatchError) as exc:
        batch.process(source, target, "text", cancel, progress, receipt=True)
    assert cancel.is_set() and exc.value.code == "cancelled"
    assert not target.exists() and not list(tmp_path.glob(".pdf-work-*"))


def test_recheck_after_hash_and_before_link(tmp_path, monkeypatch):
    target = tmp_path / "target.txt"
    events = []
    digest = storage._receipt_digest
    link = os.link

    def hashing(file, cancel):
        assert not target.exists()
        events.append("hash")
        return digest(file, cancel)

    def linking(source, dest):
        assert not receipt
        events.append("link")
        link(source, dest)

    monkeypatch.setattr(storage, "_receipt_digest", hashing)
    monkeypatch.setattr(os, "link", linking)
    data = b"ab" * (1 << 20) + b"tail"
    with storage.publication_receipt(target, Event()) as receipt:
        with storage.publish_export(target, lambda: events.append("verify")) as stream:
            stream.write(data)
    assert events == ["verify", "hash", "verify", "link"]
    assert receipt == dict(output_sha256=sha256(data).hexdigest())


def test_source_change_before_link_aborts_receipt(tmp_path):
    target = tmp_path / "changed.txt"
    checks = []

    def verify():
        if checks:
            raise ValueError("Source changed")
        checks.append(True)

    with (
        pytest.raises(ValueError, match="Source changed"),
        storage.publication_receipt(target, Event()) as receipt,
    ):
        with storage.publish_text(target, verify) as stream:
            stream.write("report")
    assert not receipt and not list(tmp_path.iterdir())


def test_receipt_is_bound_to_one_target_and_disabled_after_failure(tmp_path, monkeypatch):
    target = tmp_path / "copy.txt"
    sibling = tmp_path / "other.txt"
    with pytest.raises(ValueError), storage.publication_receipt(target, Event()):
        with storage.publish_text(sibling, lambda: None):
            pytest.fail("Unexpected staging for a different target")
    monkeypatch.setattr(storage, "_receipt_digest", lambda *_: pytest.fail("Unrequested hashing"))
    with storage.publish_text(sibling, lambda: None) as stream:
        stream.write("regular")
    assert sibling.read_bytes() == b"regular" and not target.exists()


def test_receipt_requires_protected_handle_and_never_overwrites(tmp_path, monkeypatch):
    target = tmp_path / "existing.txt"
    with monkeypatch.context() as patch:
        patch.setattr(storage, "_protected_staging", lambda directory: False)
        with pytest.raises(OSError), storage.publication_receipt(target, Event()):
            with storage.publish_text(target, lambda: None):
                pytest.fail("Cannot hash a path-only fallback")
    with pytest.raises(FileExistsError), storage.publication_receipt(target, Event()) as receipt:
        with storage.publish_text(target, lambda: None) as stream:
            stream.write("new")
            target.write_bytes(b"owner")
    assert not receipt and target.read_bytes() == b"owner"
