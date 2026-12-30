"""Compression in an explicit queue must keep the Editor's verification gates."""

import os
from threading import Event

import pytest

from benchmarks.compact import compare, generate
from core.batch import run
from tests.test_batch import cli

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Batch jobs require local NTFS")


@pytest.mark.parametrize("resume", [False, True])
def test_compression_and_no_larger_copy(tmp_path, resume):
    original = generate(tmp_path)
    before = original.read_bytes()
    options = ["--resume"] if resume else []
    code, events = cli(tmp_path, ["compress", str(original), *options])
    assert code == 0 and events[-1]["counts"] == {"completed": 1}
    first = events[-2]
    assert first["original"] == len(before) and first["pages"] == 4
    target = tmp_path / "000001-compress.pdf"
    assert 0 < first["written"] == target.stat().st_size < len(before)
    compare(original, target)
    assert original.read_bytes() == before
    saved = target.read_bytes()
    rows = run([original, target], tmp_path, "compress", resume=resume)
    if resume:
        assert rows[0] == dict(first, status="verified")
    else:
        assert rows[0]["status"] == "existing"
    assert rows[1] == dict(
        index=2,
        status="unchanged",
        code="not_smaller",
        output=None,
        original=len(saved),
        written=0,
        pages=4,
    )
    assert not (tmp_path / "000002-compress.pdf").exists()
    assert not (tmp_path / ".astra-000002-compress.receipt").exists()
    assert target.read_bytes() == saved
    assert not list(tmp_path.glob(".pdf-work-*"))


def test_compress_damaged_then_valid_and_occupied(tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"broken")
    good = generate(tmp_path)
    existing = tmp_path / "000003-compress.pdf"
    existing.write_bytes(b"keep me")
    code, events = cli(tmp_path, ["compress", str(bad), str(good), str(good)])
    assert code == 1
    assert events[-1]["counts"] == {"failed": 1, "completed": 1, "existing": 1}
    compare(good, tmp_path / "000002-compress.pdf")
    assert existing.read_bytes() == b"keep me"
    assert not (tmp_path / "000001-compress.pdf").exists()


def test_cancel_compression_before_dispatch(tmp_path):
    source = generate(tmp_path)
    cancel = Event()
    rows = run([source] * 2, tmp_path, "compress", cancel=cancel, progress=lambda _: cancel.set())
    assert [r["status"] for r in rows] == ["cancelled", "pending"]
    assert not list(tmp_path.glob("*-compress.pdf"))
