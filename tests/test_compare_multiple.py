"""Ordered reviewer choices constrain page pairing, never the pixel comparison."""

import csv
from contextlib import closing
from itertools import combinations, permutations
from threading import Event

import pytest

from core import compare, compare_align, compare_csv
from core.compare_pin import digest
from core.engine import Session
from tests.test_compare_align import edition, receipts


@pytest.mark.parametrize(
    "pin",
    [
        [[0, 1], [1, 0]],
        [[1, 1], [0, 0]],
        [[0, 0], [0, 1]],
        [[0, 0], [1, 0]],
        [[0, 0], [0, 0]],
        [[1, 1]],
        [[0, 0], [2, False]],
        [[-1, 0], [2, 1]],
        [[0, 0], [40, 1]],
        [[0, 0], [1, 40]],
        [[i, i] for i in range(33)],
    ],
)
def test_invalid_choices_rejected_before_render_or_progress(pin):
    with pytest.raises(ValueError, match="Choose one page in each PDF"):
        list(compare_align.pairs(range(40), range(40), Event(), pytest.fail, pin=pin))


def test_constrained_chain_matches_independent_exhaustive_oracle(monkeypatch):
    # Exhaust every layout of four distinct pages and every ordered two-pair
    # choice. Enumerate all legal chains independently of the production LIS.
    monkeypatch.setattr(compare_align, "_fingerprint", lambda page, cancel: (page, page, None))
    left = "ABCD"
    indices = list(range(len(left)))
    for right in permutations(left):
        matches = [(i, right.index(key)) for i, key in enumerate(left)]
        for xs in combinations(indices, 2):
            for ys in combinations(indices, 2):
                manual = list(zip(xs, ys, strict=True))
                eligible = [
                    (i, j)
                    for i, j in matches
                    if all((i, j) == (x, y) or (i - x) * (j - y) > 0 for x, y in manual)
                ]
                longest = max(
                    size
                    for size in range(len(eligible) + 1)
                    for chain in combinations(eligible, size)
                    if [j for _, j in chain] == sorted(j for _, j in chain)
                )
                exact = set()
                rows = list(
                    compare_align.pairs(
                        left, right, Event(), None, pin=[list(p) for p in manual], anchors_out=exact
                    )
                )
                assert [i for i, _ in rows if i is not None] == indices
                assert [j for _, j in rows if j is not None] == indices
                assert set(manual).issubset(rows)
                assert exact.issubset(rows) and exact.issubset(eligible)
                assert len(exact) == longest


def test_full_choice_budget_at_page_limit(monkeypatch):
    monkeypatch.setattr(compare_align, "_fingerprint", lambda page, cancel: (page, page, None))
    pin = [[i, i + 1] for i in range(9968, 9999)] + [[9999, 10000]]
    with pytest.raises(ValueError):
        list(compare_align.pairs(range(10000), range(10000), Event(), pytest.fail, pin=pin))
    pin = [[i, i + 1] for i in range(9967, 9999)]
    rows = list(compare_align.pairs(range(10000), range(10000), Event(), None, pin=pin))
    assert rows == [
        *((i, i) for i in range(9967)),
        (None, 9967),
        *(tuple(row) for row in pin),
        (9999, None),
    ]


def test_exact_ambiguous_and_changed_choices_export_real_findings(tmp_path):
    source, disk = tmp_path / "working.pdf", tmp_path / "disk.pdf"
    with edition("A__BCD") as left, edition("XA__CYD") as right:
        left.save(source)
        right.save(disk)
    originals = source.read_bytes(), disk.read_bytes()
    target = tmp_path / "review.csv"
    pin = [[0, 1], [1, 2], [2, 3], [3, 5]]
    with closing(Session(source)) as session:
        args = dict(path=disk, revision=session.revision, align=True)
        initial = compare.scan(session, Event(), None, **args)
        args["stamp"] = initial["stamp"]
        result = compare.scan(session, Event(), None, pin=pin, **args)
        assert result["codes"] == "S=RRSDW="
        expected = digest(result["codes"], pin)
        with pytest.raises(ValueError):
            compare_csv.save(
                session, Event(), None, target=target, expected=expected, pin=pin[1:], **args
            )
        assert not target.exists()
        compare_csv.save(session, Event(), None, target=target, expected=expected, pin=pin, **args)
        assert compare.scan(session, Event(), None, **args) == initial
    rows = list(csv.reader(target.read_text("ascii").splitlines(), strict=True))[1:]
    assert [row[:2] for row in rows] == [
        ["", "1"],
        ["1", "2"],
        ["2", "3"],
        ["3", "4"],
        ["", "5"],
        ["4", "6"],
        ["5", ""],
        ["6", "7"],
    ]
    assert all("pairing is uncertain" in rows[i][2] for i in (2, 3))
    assert [i for i, row in enumerate(rows) if "Manual pair" in row[2]] == [1, 2, 3, 5]
    assert "Appearance differs" in rows[5][2]
    assert originals == (source.read_bytes(), disk.read_bytes())


def test_manual_choices_split_form_warnings_without_hiding_reused_numbers():
    with receipts("1AB2Z", 130) as left, receipts("13C2Z", 130) as right:
        codes = compare._aligned(None, left, right, 0, Event(), None, pin=[[1, 2], [4, 4]])
        assert codes == "RSDW=="


def test_report_rejects_a_missing_second_choice_even_with_complete_coverage(monkeypatch):
    monkeypatch.setattr(compare_align, "pairs", lambda *a, **kw: [(0, 0), (1, 1), (2, 2)])
    with edition("ABC") as doc, pytest.raises(ValueError, match="Compare the files again"):
        compare._aligned(None, doc, doc, 0, Event(), None, pin=[[0, 0], [1, 2]])
