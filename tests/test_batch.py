"""Batch orchestration and command line. All inputs are temporary fixtures."""

import json
import os
import subprocess
import sys
from pathlib import Path
from threading import Event

import pytest

from core import batch_worker
from core.batch import run

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Local Windows batch jobs")


def cli(tmp_path, args, data=b""):
    result = subprocess.run(
        [sys.executable, "-B", "-m", "tools.batch", *args, "--output", str(tmp_path)],
        input=data,
        capture_output=True,
        timeout=40,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert not result.stderr, result.stderr
    assert str(tmp_path).encode() not in result.stdout
    return result.returncode, [json.loads(line) for line in result.stdout.splitlines()]


def test_cli_json_and_api_same_pages(source, tmp_path):
    before = source.read_bytes()
    target = tmp_path / "api"
    target.mkdir()
    [row] = run([source], target, "text")
    assert row["status"] == "completed" and row["pages"] == 3
    code, events = cli(tmp_path, ["text", "--stdin"], json.dumps([str(source)]).encode("utf8"))
    assert code == 0 and events[-1] == dict(status="summary", counts={"completed": 1})
    assert events[-2] == row
    assert (target / row["output"]).read_bytes() == (tmp_path / row["output"]).read_bytes()
    assert source.read_bytes() == before
    assert not any(source.name in str(e) or "library" in str(e) for e in events)


def test_cli_ocr_flags_skipped_scans_for_review(tmp_path):
    from benchmarks.batch_documents import read_pdf
    from benchmarks.mixed_scan_audit import generate

    source = tmp_path / "mixed.pdf"
    generate(source)
    before = source.read_bytes()
    code, events = cli(tmp_path, ["ocr", str(source)])
    assert code == 1
    assert events[-1] == dict(status="summary", counts={"review": 1})
    assert events[-2] == dict(
        index=1,
        output="000001-ocr.pdf",
        status="review",
        code="check_text_layer",
        pages=6,
        recognized=2,
        mixed=[3, 4, 5],
    )
    pages = read_pdf(tmp_path / events[-2]["output"])
    assert len(pages) == 6 and "Invoice" in pages[0]
    assert pages[2:] == read_pdf(source)[2:]
    assert source.read_bytes() == before


def test_cli_damaged_existing_then_valid(source, tmp_path):
    malformed = tmp_path / "Do not log this name.pdf"
    malformed.write_bytes(b"Broken PDF")
    sentinel = tmp_path / "000001-text.txt"
    sentinel.write_bytes(b"Owner data")
    code, events = cli(tmp_path, ["text", str(source), str(malformed), str(source)])
    assert code == 1
    assert events[-1] == dict(status="summary", counts={"completed": 1, "existing": 1, "failed": 1})
    assert sentinel.read_bytes() == b"Owner data"
    assert not (tmp_path / "000002-text.txt").exists()
    assert (tmp_path / "000003-text.txt").is_file()
    assert malformed.name not in str(events)


@pytest.mark.parametrize("payload", [b"{}", b"not json", b"[]", b'["private.pdf", 2]'])
def test_cli_rejects_invalid_manifest_without_echo(tmp_path, payload):
    code, events = cli(tmp_path, ["text", "--stdin"], payload)
    assert code == 2 and events == [dict(status="error", code="check_inputs_and_destination")]


def test_late_cancel_preserves_first_output_and_order(source, tmp_path):
    cancel = Event()

    def stop(row):
        if row["status"] == "completed":
            cancel.set()
            row.clear()

    rows = run([source] * 3, tmp_path, "text", cancel=cancel, progress=stop)
    assert [r["status"] for r in rows] == ["completed", "pending", "pending"]
    assert [r["index"] for r in rows] == [1, 2, 3]
    assert (tmp_path / rows[0]["output"]).is_file()
    assert not (tmp_path / "000002-text.txt").exists()


def test_changed_and_missing_inputs_cannot_be_substituted(source, tmp_path, monkeypatch):
    second = tmp_path / "queued.pdf"
    second.write_bytes(source.read_bytes())
    called = []

    def fake(path, target, *args, **kwargs):
        called.append(path)
        target.write_bytes(b"placeholder")
        second.write_bytes(b"replacement")
        return {"pages": 1}

    monkeypatch.setattr(batch_worker, "process", fake)
    rows = run([source, second, tmp_path / "000001-ocr.pdf"], tmp_path, "ocr")
    assert called == [source]
    assert [r["code"] for r in rows] == ["ok", "changed", "input"]


def test_pause_between_documents_revalidates_input(source, tmp_path):
    pause = Event()
    second = tmp_path / "queued.pdf"
    second.write_bytes(source.read_bytes())
    events = []

    def control(event):
        events.append((event["index"], event["status"]))
        if event["status"] == "completed":
            pause.set()
        if event["status"] == "paused":
            second.write_bytes(b"changed while paused")
            pause.clear()

    rows = run([source, second], tmp_path, "text", pause=pause, progress=control)
    assert events.count((2, "paused")) == 1
    assert [row["code"] for row in rows] == ["ok", "changed"]
    assert not (tmp_path / "000002-text.txt").exists()


def test_cancel_while_paused_keeps_remaining_pending(source, tmp_path):
    pause, stop = Event(), Event()
    pause.set()
    events = []

    def control(event):
        events.append(event)
        stop.set()

    rows = run([source, source], tmp_path, "text", pause=pause, cancel=stop, progress=control)
    assert events == [dict(index=1, status="paused")]
    assert [row["status"] for row in rows] == ["pending", "pending"]
    assert not (tmp_path / "000001-text.txt").exists()


def test_stop_before_dispatch(source, tmp_path, monkeypatch):
    stop = Event()
    monkeypatch.setattr(batch_worker, "process", lambda *_a, **_k: pytest.fail("started worker"))
    rows = run([source] * 2, tmp_path, "ocr", cancel=stop, progress=lambda event: stop.set())
    assert [r["status"] for r in rows] == ["cancelled", "pending"]


def test_explicit_local_inputs_only(tmp_path, monkeypatch):
    monkeypatch.setattr(batch_worker, "process", lambda *_a, **_k: pytest.fail("started worker"))
    rows = run(
        [
            r"\\example.invalid\private\test.pdf",
            tmp_path,
            "C:relative.pdf",
            r"C:\NUL.pdf",
            Path("..") / "test.pdf",
        ],
        tmp_path,
        "text",
    )
    assert all(row["code"] == "input" for row in rows)
    assert not list(tmp_path.iterdir())


def test_cli_stop_file_prevents_publication(source, tmp_path):
    flag = tmp_path / ".astra-stop"
    flag.write_bytes(b"leave alone")
    code, events = cli(tmp_path, ["text", str(source), "--stop-file"])
    assert code == 130 and events[-1]["counts"] == {"pending": 1}
    assert flag.read_bytes() == b"leave alone"
    assert not (tmp_path / "000001-text.txt").exists()


def test_cli_live_stop_file(source, tmp_path):
    # Interrupt a real CLI without sending a console event to any other process.
    from queue import Queue
    from threading import Thread

    proc = subprocess.Popen(
        [
            sys.executable,
            "-B",
            "-m",
            "tools.batch",
            "text",
            *[str(source)] * 8,
            "--output",
            str(tmp_path),
            "--stop-file",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    lines = Queue()

    def read():
        for line in proc.stdout:
            lines.put(line)

    thread = Thread(target=read, daemon=True)
    thread.start()
    try:
        first = json.loads(lines.get(timeout=12))
        assert first["status"] == "running"
        (tmp_path / ".astra-stop").touch()
        assert proc.wait(timeout=20) == 130
        thread.join(timeout=5)
        assert not thread.is_alive() and not proc.stderr.read()
        records = []
        while not lines.empty():
            records.append(json.loads(lines.get_nowait()))
        assert records[-1]["status"] == "summary"
        assert records[-1]["counts"]["pending"] >= 1
        assert not list(tmp_path.glob(".pdf-work-*"))
        assert len(list(tmp_path.glob("*-text.txt"))) == records[-1]["counts"].get("completed", 0)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdout.close()
        proc.stderr.close()


def test_malformed_drawing_does_not_leak_worker_diagnostics(tmp_path, monkeypatch):
    import pymupdf as pdf

    source = tmp_path / "odd.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((45, 70), "Ordinary text")
        ref = page.get_contents()[0]
        doc.update_stream(ref, doc.xref_stream(ref) + b"\n/PrivateResourceName Do\n")
        doc.save(source)
    logs = []
    for key in ("PYMUPDF_MESSAGE", "PYMUPDF_LOG"):
        log = tmp_path / f"{key}.txt"
        log.write_bytes(b"keep this file")
        monkeypatch.setenv(key, f"path:{log}")
        logs.append(log)
    code, events = cli(tmp_path, ["text", str(source)])
    assert [p.read_bytes() for p in logs] == [b"keep this file"] * 2
    assert code in (0, 1)
    assert events[-1]["status"] == "summary"
    assert "PrivateResourceName" not in str(events)
