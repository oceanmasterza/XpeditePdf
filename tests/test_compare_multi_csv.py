"""Report each manual pair beside its independent comparison finding."""

import csv
from contextlib import closing
from io import BytesIO
from threading import Event

import pytest

from core import compare_csv
from core.compare_pin import digest
from core.engine import Session
from tests.test_compare_align import edition
from tests.test_compare_pin import review


def staged(codes, pin):
    stream = BytesIO()
    compare_csv._write(stream, codes, Event(), True, pin)
    compare_csv._check(stream, codes, Event(), True, pin)
    return stream.getvalue()


def test_single_pair_csv_stays_byte_identical():
    assert staged("SD", [0, 1]) == (
        b"Working page,File on disk page,Suggested alignment (manual pair: working page 1 "
        b"with disk page 2) - Screen comparison (maximum edge 1536 px)\r\n"
        b",1,Unpaired disk page\r\n1,2,Appearance differs\r\n"
    )


def test_multi_pair_csv_marks_only_manual_rows_and_keeps_uncertainty():
    codes = "SDW=RGX="
    pin = [[0, 1], [2, 2], [3, 3], [4, 4], [5, 5]]
    raw = staged(codes, pin)
    header, *rows = csv.reader(raw.decode("ascii").splitlines(), strict=True)
    assert header == [
        "Working page",
        "File on disk page",
        "Suggested alignment (5 manual pairs marked below) - Screen comparison (maximum edge 1536 px)",
    ]
    assert rows == [
        ["", "1", "Unpaired disk page"],
        ["1", "2", "Manual pair - Appearance differs"],
        ["2", "", "Unpaired working page"],
        ["3", "3", "Manual pair - No visible difference at checked resolution"],
        ["4", "4", "Manual pair - Looks alike but pairing is uncertain"],
        ["5", "5", "Manual pair - Page size or rotation differs"],
        ["6", "6", "Manual pair - Not checked"],
        ["7", "7", "No visible difference at checked resolution"],
    ]
    with pytest.raises(ValueError):
        compare_csv._check(BytesIO(raw), codes, Event(), True, pin[1:] + [[6, 6]])
    with pytest.raises(ValueError):
        compare_csv._check(
            BytesIO(raw.replace(b"Manual pair - ", b"", 1)), codes, Event(), True, pin
        )


def test_maximum_pairs_with_large_page_numbers_fit_the_staged_line_limit():
    pin = [[i, i + 1] for i in range(9967, 9999)]
    rows = staged("S" + "R" * 9999, pin).splitlines(keepends=True)
    assert len(rows) == 10001 and max(map(len, rows)) < 512
    assert b"32 manual pairs" in rows[0]
    assert rows[-1].startswith(b"9999,10000,Manual pair - ")
    assert sum(b"Manual pair - " in row for row in rows) == 32


def test_unpaired_tail_cannot_satisfy_a_manual_pair():
    # On W the two cumulative counts can equal the requested numbers, but
    # this working page has no counterpart in the report.
    with pytest.raises(ValueError):
        staged("==W", [[0, 0], [2, 1]])


def test_save_refuses_different_pairs_even_with_identical_codes(tmp_path):
    source = tmp_path / "Forms.pdf"
    target = tmp_path / "Results.csv"
    with edition("____") as doc:
        doc.save(source)
    pin = [[0, 0], [3, 3]]
    with closing(Session(source)) as session:
        initial, opts = review(session, source)
        assert initial["codes"] == "RRRR"
        opts.update(expected=digest("RRRR", pin), target=target)
        with pytest.raises(ValueError):
            compare_csv.save(session, Event(), None, pin=[[0, 0], [2, 2]], **opts)
        assert not target.exists() and not list(tmp_path.glob(".pdf-work-*"))
        assert compare_csv.save(session, Event(), None, pin=pin, **opts) == {"rows": 4}
    assert target.read_bytes() == staged("RRRR", pin)
