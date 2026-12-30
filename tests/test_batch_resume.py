"""Windows receipt integrity, incomplete commits and review gates."""

import os
from contextlib import closing
from threading import Event

import pytest

from core import batch_resume, batch_worker
from core.batch import run
from core.engine import Session
from core.translation import available

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows receipts")


def execute(source, root, operation="text", **kwargs):
    [row] = run([source], root, operation, resume=True, **kwargs)
    assert "output_sha256" not in row and str(source) not in str(row)
    return row


def test_same_workflow_identity_in_both_packaged_hosts(tmp_path):
    console = tmp_path / "Batch.exe"
    editor = tmp_path / "Editor.exe"
    console.write_bytes(b"console")
    with pytest.raises(OSError):
        batch_resume._packaged_id(console)
    editor.write_bytes(b"desktop")
    original = batch_resume._packaged_id(editor)
    assert batch_resume._packaged_id(console) == original
    editor.write_bytes(b"changed")
    updated = batch_resume._packaged_id(console)
    assert original != updated
    console.write_bytes(b"changed too")
    assert batch_resume._packaged_id(editor) != updated
    with pytest.raises(ValueError):
        batch_resume._packaged_id(tmp_path / "Another.exe")


@pytest.mark.parametrize("operation", ["text", "ocr", "translate"])
def test_verified_skip_never_starts_worker(source, tmp_path, monkeypatch, operation):
    if operation == "translate" and not available():
        pytest.skip("Optional translation pack unavailable")
    row = execute(source, tmp_path, operation)
    assert row["status"] == "completed"
    monkeypatch.setattr(batch_worker, "process", lambda *_a, **_k: pytest.fail("reprocessed"))
    assert execute(source, tmp_path, operation) == dict(row, status="verified")
    if operation == "ocr":
        assert execute(source, tmp_path, operation, language="spa")["status"] == "existing"
        with closing(Session(tmp_path / row["output"])) as user:
            user.edit("rotate", 0, Event(), None, angle=90)
            assert execute(source, tmp_path, operation)["code"] == "recovery"
    if operation == "translate":
        assert execute(source, tmp_path, operation, pair="es-en")["status"] == "existing"


def test_receipt_binding_and_no_adoption(source, tmp_path, monkeypatch):
    row = execute(source, tmp_path)
    target = tmp_path / row["output"]
    token = tmp_path / ".astra-000001-text.receipt"
    original = token.read_bytes()
    output = target.read_bytes()
    other = tmp_path / "other.pdf"
    other.write_bytes(source.read_bytes())
    assert execute(other, tmp_path)["status"] == "existing"
    source.write_bytes(source.read_bytes() + b"\n")
    assert execute(source, tmp_path)["status"] == "existing"
    source.write_bytes(other.read_bytes())
    with monkeypatch.context() as patch:
        patch.setattr(batch_resume, "engine_id", lambda: "another build")
        assert execute(source, tmp_path)["status"] == "existing"
    assert execute(source, tmp_path)["status"] == "verified"
    for blob in (b"", b"bad", bytes(4097), original[:-4]):
        token.write_bytes(blob)
        assert execute(source, tmp_path)["status"] == "existing"
        assert target.read_bytes() == output and token.read_bytes() == blob
    token.unlink()
    assert execute(source, tmp_path)["status"] == "existing"
    token.write_bytes(original)
    target.unlink()
    row = execute(source, tmp_path)
    assert row["code"] == "orphan" and row["output"] is None
    assert not target.exists() and token.read_bytes() == original


def test_hardlinks_and_moved_receipts(source, tmp_path):
    row = execute(source, tmp_path)
    moved = tmp_path / "moved"
    moved.mkdir()
    for path in (tmp_path / row["output"], tmp_path / ".astra-000001-text.receipt"):
        link = moved / path.name
        link.hardlink_to(path)
        assert execute(source, tmp_path)["status"] == "existing"
        link.unlink()
        link.write_bytes(path.read_bytes())
    assert execute(source, moved)["status"] == "existing"
    assert execute(source, tmp_path)["status"] == "verified"


@pytest.mark.parametrize("failure", ["stop", "race", "changed"])
def test_published_copy_survives_receipt_failure(source, tmp_path, monkeypatch, failure):
    process = batch_worker.process
    stop = Event()
    token = tmp_path / ".astra-000001-text.receipt"

    def after(*args, **kwargs):
        result = process(*args, **kwargs)
        if failure == "stop":
            stop.set()
        elif failure == "race":
            token.write_bytes(b"other receipt")
        else:
            args[1].write_bytes(b"other file")
        return result

    monkeypatch.setattr(batch_worker, "process", after)
    row = execute(source, tmp_path, cancel=stop)
    assert row["status"] == "review" and row["code"] == "unreceipted"
    output = tmp_path / row["output"]
    assert output.exists()
    if failure == "race":
        assert token.read_bytes() == b"other receipt"
    else:
        assert not token.exists()
    assert execute(source, tmp_path)["status"] == "existing"
    assert not list(tmp_path.glob(".pdf-work-*"))
