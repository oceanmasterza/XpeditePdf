"""A reviewed list cannot silently become a report on a different revision."""

import csv
from contextlib import closing
from hashlib import sha256
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pytest

from core import compare, compare_csv
from core.engine import Session
from tests.test_compare import field_notes


def request(session, other, out):
    report = compare.scan(session, Event(), None, revision=session.revision, path=other)
    return dict(
        revision=session.revision,
        path=other,
        stamp=report["stamp"],
        expected=sha256(report["codes"].encode("ascii")).hexdigest(),
        target=out,
    )


@pytest.mark.parametrize("shorter", [False, True])
def test_all_rows_and_unnamed_unpaired_pages(tmp_path, shorter):
    left = tmp_path / "=other.pdf"
    right = tmp_path / "+chosen.pdf"
    output = tmp_path / "All pages.csv"
    a = field_notes(left)
    with pdf.open() as doc:
        doc.new_page(width=288, height=192)
        doc.save(right)
    b = right.read_bytes()
    if shorter:
        left, right, a, b = right, left, b, a
    with closing(Session(left)) as session:
        args = request(session, right, output)
        assert compare_csv.save(session, Event(), None, **args) == {"rows": 10}
        saved = output.read_bytes()
        with pytest.raises(FileExistsError):
            compare_csv.save(session, Event(), None, **args)
        assert output.read_bytes() == saved
        assert not session.state()["dirty"]
    rows = list(csv.reader(saved.decode("utf8").splitlines(), strict=True))
    assert len(rows) == 11 and all(len(row) == 3 for row in rows)
    assert rows[1] == ["1", "1", "Appearance differs"]
    assert rows[-1] == (
        ["", "10", "File on disk page only"] if shorter else ["10", "", "Working page only"]
    )
    for text in (left.name, right.name, "Survey", "Open", "Field notes"):
        assert text.encode() not in saved
    assert left.read_bytes() == a and right.read_bytes() == b


@pytest.mark.parametrize("fault", ["empty", "replace", "extra", "cancel", "generation", "full"])
def test_prepublication_failure_preserves_session_and_originals(tmp_path, monkeypatch, fault):
    left, right, target = tmp_path / "Alpha.pdf", tmp_path / "Beta.pdf", tmp_path / "Report.csv"
    a, b = field_notes(left), field_notes(right, True)
    cancel = Event()
    with closing(Session(left)) as session:
        session.edit("rotate", 0, cancel, None, angle=90)
        (journal,) = tmp_path.rglob("*.dpapi")
        checkpoint = journal.read_bytes()
        args = request(session, right, target)
        original = compare_csv._write

        def inject(stream, codes, event, align):
            if fault == "empty":
                return
            original(stream, codes, event, align)
            if fault == "replace":
                stream.seek(0)
                stream.write(b"Changed")
            elif fault == "extra":
                stream.write(b"unexpected\r\n")
            elif fault == "cancel":
                event.set()
            elif fault == "generation":
                session.revision += 1
            elif fault == "full":
                raise OSError("synthetic disk full")

        with monkeypatch.context() as patch:
            patch.setattr(compare_csv, "_write", inject)
            with pytest.raises(
                {"cancel": InterruptedError, "full": OSError}.get(fault, ValueError)
            ):
                compare_csv.save(session, cancel, None, **args)
        assert not target.exists() and not list(tmp_path.rglob(".pdf-work-*"))
        assert journal.read_bytes() == checkpoint and session.state()["dirty"]
        session.revision = args["revision"]
        compare_csv.save(session, Event(), None, **args)
        assert target.is_file() and journal.read_bytes() == checkpoint
    assert left.read_bytes() == a and right.read_bytes() == b


def test_recheck_requested_files_and_status(tmp_path):
    a, b, out = tmp_path / "A.pdf", tmp_path / "B.pdf", tmp_path / "report.csv"
    field_notes(a)
    field_notes(b)
    with closing(Session(a)) as session:
        opts = request(session, b, out)
        for bad in (
            dict(expected="0" * 64),
            dict(stamp=None),
            dict(target=out.with_suffix(".txt")),
        ):
            with pytest.raises(ValueError):
                compare_csv.save(session, Event(), None, **(opts | bad))
        b.unlink()
        field_notes(b, True)
        with pytest.raises(ValueError):
            compare_csv.save(session, Event(), None, **opts)
    assert not out.exists() and not list(tmp_path.rglob(".pdf-work-*"))


def test_verify_after_multiple_buffer_flushes():
    codes = "XDGS=W" * 1100
    stream = BytesIO()
    compare_csv._write(stream, codes, Event())
    assert stream.tell() > 131072
    compare_csv._check(stream, codes, Event())
    rows = stream.getvalue().splitlines()
    assert len(rows) == 6601
    assert rows[1] == b"1,1,Not checked"
    assert rows[-1] == b"6600,,Working page only"


def test_shifted_csv_counts_each_side_and_discloses_suggested_pairing():
    codes = "XDGS=W" * 1100
    stream = BytesIO()
    compare_csv._write(stream, codes, Event(), True)
    compare_csv._check(stream, codes, Event(), True)
    rows = stream.getvalue().splitlines()
    assert b"Suggested alignment" in rows[0]
    assert rows[-3] == b",5499,Unpaired disk page"
    assert rows[-1] == b"5500,,Unpaired working page"
    with pytest.raises(ValueError):
        compare_csv._check(stream, codes, Event())
