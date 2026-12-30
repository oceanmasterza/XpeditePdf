"""One manual page pair constrains alignment while both files remain unchanged."""

import csv
from contextlib import closing
from hashlib import sha256
from io import BytesIO
from threading import Event

import pytest

from core import compare, compare_align, compare_csv
from core.compare_pin import digest
from core.engine import Session
from core.worker import DocumentWorker
from tests.test_compare_align import edition
from tests.test_compare_worker import request


def review(session, path):
    opts = dict(revision=session.revision, path=path, align=True)
    report = compare.scan(session, Event(), None, **opts)
    return report, dict(opts, stamp=report["stamp"])


def test_changed_first_sheet_after_cover_and_reset(tmp_path):
    source, disk, out = tmp_path / "A.pdf", tmp_path / "B.pdf", tmp_path / "pages.csv"
    with edition("ABC") as left, edition("ZXBC") as right:
        left.save(source)
        right.save(disk)
    originals = source.read_bytes(), disk.read_bytes()
    with closing(Session(source)) as session:
        first, opts = review(session, disk)
        assert first["codes"] == "DS=="
        pin = [0, 1]
        report = compare.scan(session, Event(), None, pin=pin, **opts)
        assert report == dict(first, codes="SD==")
        reply, pixels = compare.preview(
            session,
            Event(),
            index=1,
            code="D",
            pair=pin,
            path=disk,
            revision=session.revision,
            stamp=first["stamp"],
        )
        assert reply["pair"] == pin and pixels
        assert compare_csv.save(
            session,
            Event(),
            None,
            pin=pin,
            target=out,
            expected=digest(report["codes"], pin),
            **opts,
        ) == {"rows": 4}
        assert compare.scan(session, Event(), None, pin=None, **opts) == first
        assert not session.state()["dirty"]
    assert originals == (source.read_bytes(), disk.read_bytes())
    rows = list(csv.reader(out.read_text("ascii").splitlines(), strict=True))
    assert "manual pair: working page 1 with disk page 2" in rows[0][2]
    assert rows[1:] == [
        ["", "1", "Unpaired disk page"],
        ["1", "2", "Appearance differs"],
        ["2", "3", "No visible difference at checked resolution"],
        ["3", "4", "No visible difference at checked resolution"],
    ]
    with pytest.raises(ValueError):
        compare_csv._check(BytesIO(out.read_bytes()), "SD==", Event(), True, [1, 2])


def test_indistinguishable_forms_cannot_substitute_another_pair(tmp_path):
    source, target = tmp_path / "forms.pdf", tmp_path / "forms.csv"
    with edition("___") as doc:
        doc.save(source)
    with closing(Session(source)) as session:
        initial, opts = review(session, source)
        assert initial["codes"] == "RRR"
        pin = [0, 0]
        assert compare.scan(session, Event(), None, pin=pin, **opts) == initial
        assert digest("RRR") == sha256(b"RRR").hexdigest()
        expected = digest("RRR", pin)
        for other in (None, [1, 1]):
            with pytest.raises(ValueError):
                compare_csv.save(
                    session, Event(), None, expected=expected, pin=other, target=target, **opts
                )
            assert not target.exists()
        compare_csv.save(session, Event(), None, expected=expected, pin=pin, target=target, **opts)
        assert target.read_bytes().count(b"Looks alike but pairing is uncertain") == 3


def test_reject_invalid_requests_and_missing_pair(session, source, tmp_path, monkeypatch):
    first, opts = review(session, source)
    target = tmp_path / "pages.csv"
    for bad in ([], [0], [0, 1, 2], (0, 1), "01", [False, 1], [0, 1.0], [-1, 0], [3, 0], [0, 3]):
        with pytest.raises(ValueError):
            compare.scan(session, Event(), None, pin=bad, **opts)
        with pytest.raises(ValueError):
            compare_csv.save(
                session, Event(), None, target=target, expected="0" * 64, pin=bad, **opts
            )
        assert not target.exists()
    for bad in (dict(align=False), dict(align=1), dict(stamp=None), dict(stamp=[True] * 5)):
        with pytest.raises(ValueError):
            compare.scan(session, Event(), None, pin=[0, 1], **(opts | bad))
    with pytest.raises(ValueError):
        compare_csv.save(
            session,
            Event(),
            None,
            target=target,
            expected=digest(first["codes"]),
            pin=[0, 0],
            **dict(opts, align=False),
        )
    monkeypatch.setattr(compare_align, "pairs", lambda *a, **k: [(0, 0), (1, 1), (2, 2)])
    with pytest.raises(ValueError):
        compare.scan(session, Event(), None, pin=[0, 1], **opts)
    assert not target.exists()


def test_pin_checks_live_revision_cancellation_and_replaced_disk(session, source, tmp_path):
    original = source.read_bytes()
    disk = tmp_path / "copy.pdf"
    disk.write_bytes(original)
    _, old = review(session, disk)
    session.edit("rotate", 0, Event(), None, angle=90)
    with pytest.raises(ValueError):
        compare.scan(session, Event(), None, pin=[0, 0], **old)
    first, opts = review(session, disk)
    assert first["codes"] == "G=="
    assert compare.scan(session, Event(), None, pin=[0, 0], **opts) == first
    cancel = Event()
    with pytest.raises(InterruptedError):
        compare.scan(session, cancel, lambda *_: cancel.set(), pin=[0, 0], **opts)
    disk.unlink()
    with edition("XYZ") as doc:
        doc.save(disk)
    for pin in (None, [0, 0]):
        with pytest.raises(ValueError):
            compare.scan(session, Event(), None, pin=pin, **opts)
    assert session.state()["dirty"] and source.read_bytes() == original


def test_worker_manual_pair_with_unsaved_edit_on_same_file(source, tmp_path):
    original = source.read_bytes()
    target = tmp_path / "review.csv"
    with closing(DocumentWorker()) as worker:
        request(worker, "open", path=str(source))
        state = request(worker, "edit", kind="rotate", index=0, angle=90)
        opts = dict(path=str(source), revision=state["revision"], align=True)
        report = request(worker, "compare", **opts)
        assert report["codes"] == "G=="
        manual = dict(opts, stamp=report["stamp"], pin=[1, 0])
        revised = request(worker, "compare", **manual)
        assert revised == dict(report, codes="WDS=")
        assert request(
            worker,
            "compare_csv",
            **manual,
            target=str(target),
            expected=digest(revised["codes"], manual["pin"]),
        ) == {"rows": 4}
        assert "working page 2 with disk page 1" in target.read_text("ascii")
        assert request(worker, "compare", **dict(manual, pin=None)) == report
        request(worker, "edit", kind="undo", index=0)
        request(worker, "compare", reject=True, **manual)
    assert source.read_bytes() == original
