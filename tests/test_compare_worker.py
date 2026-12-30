"""Exercise the comparison protocol and full RGB strip delivery without a GUI."""

import csv
import json
import os
from contextlib import closing
from hashlib import sha256

import pymupdf as pdf
import pytest

from core.worker import MAX_HEADER_BYTES, DocumentWorker, strip_height
from core.workspace_stamp import stamp_at
from tests.test_compare import field_notes
from tests.test_page_source import Script
from tests.test_password_worker import specimen, submit

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows selected-file identity")


def request(worker, action, *, reject=False, frame=False, **options):
    pipe = worker.pipe
    pipe.send_bytes(json.dumps(dict(action=action, **options)).encode())
    progress = []
    for _ in range(32):
        assert pipe.poll(15)
        reply = json.loads(pipe.recv_bytes(MAX_HEADER_BYTES))
        if set(reply) != {"progress"}:
            break
        progress.append(reply["progress"])
    if reject:
        assert set(reply) == {"error"} and reply["error"]
        return
    assert set(reply) == {"data", "pixels"} and reply["pixels"] is frame
    data = reply["data"]
    if action == "compare":
        total = max(data["working"], data["selected"])
        if options.get("align"):
            total = 2 * (data["working"] + data["selected"])
            assert progress == sorted(progress)
        assert progress[0] == [0, total] and progress[-1] == [total, total]
    if not frame:
        return data
    width, height = data["width"], data["height"]
    step = strip_height(width, height)
    assert step < height  # Exercise the multi-strip branch with the two-page view.
    pixels = bytearray()
    for y in range(0, height, step):
        assert pipe.poll(15)
        size = width * 3 * min(step, height - y)
        block = pipe.recv_bytes(size)
        assert len(block) == size
        pixels.extend(block)
    return data, pixels


def test_shifted_worker_maps_both_sides_and_rechecks_csv(tmp_path):
    left, right = tmp_path / "Working.pdf", tmp_path / "Disk.pdf"
    original = field_notes(left)
    with pdf.open(left) as doc:
        doc.delete_page(6)
        doc.new_page(pno=1, width=288, height=192)
        doc.save(right)
    disk = right.read_bytes()
    output = tmp_path / "Comparison.csv"
    with closing(DocumentWorker()) as worker:
        request(worker, "open", path=str(left))
        args = dict(revision=0, path=str(right))
        normal = request(worker, "compare", **args)
        report = request(worker, "compare", align=True, **args)
        assert report["align"] is True
        assert report["codes"] == "=S=====W===" != normal["codes"]
        preview = dict(args, stamp=report["stamp"])
        for row, pair in [(1, [None, 1]), (2, [1, 2]), (7, [6, None]), (10, [9, 9])]:
            data, _ = request(
                worker,
                "compare_preview",
                frame=True,
                **preview,
                index=row,
                code=report["codes"][row],
                pair=pair,
            )
            assert data["pair"] == pair
        for bad in ([True, 2], [1, -1], [1, 3], [0, 0], [None, 1], [1], "12"):
            request(worker, "compare_preview", reject=True, **preview, index=2, code="=", pair=bad)
        save = dict(
            preview, target=str(output), expected=sha256(report["codes"].encode()).hexdigest()
        )
        request(worker, "compare_csv", reject=True, **save)
        assert not output.exists()
        assert request(worker, "compare_csv", align=True, **save) == {"rows": 11}
        with output.open(newline="", encoding="ascii") as stream:
            rows = list(csv.reader(stream))[1:]
        assert [row[:2] for row in rows] == [
            ["1", "1"],
            ["", "2"],
            ["2", "3"],
            ["3", "4"],
            ["4", "5"],
            ["5", "6"],
            ["6", "7"],
            ["7", ""],
            ["8", "8"],
            ["9", "9"],
            ["10", "10"],
        ]
        request(worker, "edit", kind="rotate", index=0, angle=90)
        request(worker, "compare_preview", reject=True, **preview, index=2, code="=", pair=[1, 2])
        request(worker, "edit", kind="undo", index=0)
    assert left.read_bytes() == original and right.read_bytes() == disk


def test_spawned_comparison_and_preview_cancel_stale_retry_and_undo(tmp_path):
    source, other = tmp_path / "Field notes.pdf", tmp_path / "Révision.pdf"
    original, revised = field_notes(source), field_notes(other, revised=True)
    selected = dict(path=str(other), revision=0)
    with closing(DocumentWorker()) as worker:
        opened = request(worker, "open", path=str(source))
        assert opened["count"] == 10 and opened["can_copy"]
        worker.cancel.set()
        request(worker, "compare", reject=True, **selected)
        worker.cancel.clear()
        report = request(worker, "compare", **selected)
        assert report == dict(
            codes="=DDDD=DDGG", working=10, selected=10, revision=0, stamp=list(stamp_at(other))
        )
        preview = dict(selected, stamp=report["stamp"], index=3, code="D")
        request(worker, "compare_preview", **dict(preview, code="="), reject=True)
        data, pixels = request(worker, "compare_preview", frame=True, **preview)
        assert (data["index"], data["revision"], data["code"]) == (3, 0, "D")
        w, h = data["left"]
        assert data["right"] == [w, h] and (data["width"], data["height"]) == (2 * w, h)
        assert any(x0 <= w // 2 < x1 and y0 <= h // 2 < y1 for x0, y0, x1, y1 in data["boxes"])
        # The beacon is centered in both cells. Check the original RGB, with no overlay.
        offset = 3 * (h // 2 * 2 * w + w // 2)
        assert pixels[offset : offset + 3] == b"\x00\x00\xff"
        assert pixels[offset + w * 3 : offset + w * 3 + 3] == b"\xff\x00\x00"
        with other.open("r+b") as handle:
            assert handle.read() == revised
        with pytest.raises(OSError), source.open("r+b"):
            pass
        state = request(worker, "edit", kind="rotate", index=0, angle=90)
        assert state["dirty"]
        (journal,) = tmp_path.rglob("*.dpapi")
        checkpoint = journal.read_bytes()
        # Sheet 4 still visibly differs. The old result must expire anyway.
        request(worker, "compare_preview", reject=True, **preview)
        fresh = request(worker, "compare", path=str(source), revision=state["revision"])
        assert fresh["codes"] == "G" + "=" * 9 and journal.read_bytes() == checkpoint
        state = request(worker, "edit", kind="undo", index=0)
        assert state["redo"] and not state["dirty"] and not journal.exists()
    for path, expected in ((source, original), (other, revised)):
        with path.open("r+b") as handle:
            assert handle.read() == expected
    assert not list(tmp_path.rglob("*.dpapi"))


def test_comparison_unavailable_after_password_prompt(tmp_path, source):
    path, password, _ = specimen(tmp_path, role="owner")
    selected = dict(path=str(source), revision=0)
    job = Script(
        path,
        submit(password),
        dict(action="compare", **selected),
        dict(action="compare_preview", index=0, code="G", stamp=list(stamp_at(source)), **selected),
        dict(action="find", index=0, query="Ledger", direction=1),
    )
    prompt, state, scan, preview, found = job.run()
    assert prompt["data"]["password_required"] and not state["data"]["can_copy"]
    assert set(scan) == set(preview) == {"error"} and not job.strips
    assert found["data"]["hits"] and not list(tmp_path.rglob("*.dpapi"))
