"""Ordered page alignment on generated PDFs and bounded synthetic sequences."""

import os
from contextlib import closing
from itertools import permutations
from threading import Event

import pymupdf as pdf
import pytest

from core import compare, compare_csv
from core import compare_align as align
from core.compare_pin import digest
from core.compare_pixels import assess
from core.engine import Session


def edition(labels):
    doc = pdf.open()
    for label in labels:
        page = doc.new_page(width=240, height=80)
        if label != "_":
            page.insert_text((32, 48), label, fontsize=20)
    return doc


def collect(left, right):
    progress = []
    rows = list(align.pairs(left, right, Event(), lambda n, t: progress.append((n, t))))
    total = len(left) + len(right)
    assert progress[0] == (0, total) and progress[-1] == (total, total)
    assert progress == sorted(set(progress)) and all(t == total for _, t in progress)
    assert [i for i, _ in rows if i is not None] == list(range(len(left)))
    assert [j for _, j in rows if j is not None] == list(range(len(right)))
    assert (None, None) not in rows
    return rows


def test_added_cover_changed_sheet_and_deleted_middle_page(tmp_path):
    source, disk = tmp_path / "Working.pdf", tmp_path / "Disk.pdf"
    with edition("ABXCD") as left, edition("ZAYCE") as right:
        left.save(source)
        right.save(disk)
    original = source.read_bytes(), disk.read_bytes()
    with pdf.open(source) as left, pdf.open(disk) as right:
        result = collect(left, right)
        assert result == [(None, 0), (0, 1), (1, 2), (2, None), (3, 3), (4, 4)]
        assert collect(right, left) == [(y, x) for x, y in result]
        assert not left.is_dirty and not right.is_dirty
        assert (
            "".join(
                assess(
                    left[i] if i is not None else None, right[j] if j is not None else None, Event()
                )
                for i, j in result
            )
            == "S=DW=D"
        )
    assert original == (source.read_bytes(), disk.read_bytes())


def test_repeat_on_either_side_is_not_an_anchor():
    # Both first-occurrence and last-occurrence heuristics would incorrectly
    # force one of the two blank sheets to match the single later blank.
    with edition("A__B") as left, edition("AXY_B") as right:
        expected = [(0, 0), (1, 1), (2, 2), (None, 3), (3, 4)]
        assert collect(left, right) == expected
        assert collect(right, left) == [(y, x) for x, y in expected]
    with edition("___") as left, edition("___") as right:
        assert collect(left, right) == [(0, 0), (1, 1), (2, 2)]


def receipts(labels, number_y):
    doc = pdf.open()
    for label in labels:
        page = doc.new_page(width=544, height=768)
        if not label.isdigit():
            page.insert_text((60, 300), label, fontsize=60)
            continue
        for y in range(165, 650, 50):
            page.draw_rect((60, y, 480, y + 45), width=2)
        page.insert_text((60, number_y), f"Receipt 1100{label}", fontsize=14)
    return doc


@pytest.mark.parametrize("number_y", [735, 130], ids=["footer", "small-field"])
@pytest.mark.parametrize("labels", ["A123B", "A312B", "A132B"])
def test_similar_surplus_form_warns_on_both_sides_without_moving_pairs(number_y, labels):
    with receipts("A12B", number_y) as left, receipts(labels, number_y) as right:
        expected = [("A12B".find(key) if key != "3" else None, j) for j, key in enumerate(labels)]
        for a, b, rows in ((left, right, expected), (right, left, [(y, x) for x, y in expected])):
            confident = set()
            assert list(align.pairs(a, b, Event(), None, anchors_out=confident)) == rows
            assert confident == {rows[0], rows[-1]}


def test_manual_pair_separates_opposing_gaps_for_form_warnings():
    with receipts("1AB2", 130) as left, receipts("13C2", 130) as right:
        expected = [(0, 0), (None, 1), (1, 2), (2, None), (3, 3)]
        for a, b, rows in ((left, right, expected), (right, left, [(y, x) for x, y in expected])):
            confident = set()
            pairs = align.pairs(a, b, Event(), None, anchors_out=confident, pin=list(rows[2]))
            assert list(pairs) == rows
            assert confident == {(3, 3)}


def test_unrelated_insert_does_not_discredit_a_run_of_similar_forms():
    with receipts("12", 130) as left, receipts("A12", 130) as right:
        confident = set()
        assert list(align.pairs(left, right, Event(), None, anchors_out=confident)) == [
            (None, 0),
            (0, 1),
            (1, 2),
        ]
        assert confident == {(0, 1), (1, 2)}


@pytest.mark.skipif(os.name != "nt", reason="Windows selected-file identity")
def test_reused_numbers_keep_warning_in_csv_and_manual_pair_reveals_real_changes(tmp_path):
    source, disk = tmp_path / "before.pdf", tmp_path / "after.pdf"
    with receipts("12", 130) as left, receipts("123", 130) as right:
        left.save(source)
        right.save(disk)
    with closing(Session(source)) as session:
        args = dict(revision=session.revision, path=disk, align=True)
        initial = compare.scan(session, Event(), None, **args)
        assert initial["codes"] == "RRS"
        args["stamp"] = initial["stamp"]
        for pin, codes in ((None, "RRS"), ([0, 1], "SDD")):
            result = compare.scan(session, Event(), None, pin=pin, **args)
            assert result["codes"] == codes
            target = tmp_path / f"{codes}.csv"
            compare_csv.save(
                session, Event(), None, pin=pin, expected=digest(codes, pin), target=target, **args
            )
            data = target.read_bytes()
            assert data.count(b"Looks alike but pairing is uncertain") == codes.count("R")
            assert data.count(b"Appearance differs") == codes.count("D")


@pytest.mark.parametrize("change", ["rotation", "dimensions", "annotation", "hairline"])
def test_visible_geometry_and_fine_differences_prevent_false_anchors(change):
    with edition("_A") as left, edition("B_A") as right:
        page = right[1]
        if change == "rotation":
            page.set_rotation(180)
        elif change == "dimensions":
            page.set_cropbox(pdf.Rect(0, 0, 120, 40))
        elif change == "annotation":
            page.add_text_annot((40, 22), "Pending")
        else:
            page.draw_line((4, 44), (4.5, 44), width=0.1, color=(1, 0, 0))
        assert collect(left, right) == [(0, 0), (None, 1), (1, 2)]


@pytest.mark.parametrize(
    ("working", "selected", "expected"),
    [
        ("ABC", "ZABC", [(None, 0), (0, 1), (1, 2), (2, 3)]),
        ("ABC", "ZAYC", [(None, 0), (0, 1), (1, 2), (2, 3)]),
        ("ABC", "ZAXY", [(0, 0), (1, 1), (2, 2), (None, 3)]),
        ("ABC", "ZBAC", [(0, 0), (1, 1), (2, 2), (None, 3)]),
        ("AAA", "ZAAA", [(0, 0), (1, 1), (2, 2), (None, 3)]),
        ("ABC", "ZAAB", [(0, 0), (1, 1), (2, 2), (None, 3)]),
        ("ABC", "ZAB", [(0, 0), (1, 1), (2, 2)]),
    ],
)
def test_only_corroborated_offsets_can_shift_renumbered_sheets(
    monkeypatch, working, selected, expected
):
    monkeypatch.setattr(align, "_fingerprint", lambda page, cancel: (page, page.upper(), None))
    exact = set()
    actual = list(align.pairs(working, selected.lower(), Event(), None, anchors_out=exact))
    assert actual == expected
    assert not exact
    assert collect(selected.lower(), working) == [(b, a) for a, b in expected]


def test_unique_whole_sheets_take_precedence_over_crossing_bodies(monkeypatch):
    monkeypatch.setattr(align, "_fingerprint", lambda page, cancel: (page, page.upper(), None))
    assert collect("ABC", "CZab") == [(0, None), (1, None), (2, 0), (None, 1), (None, 2), (None, 3)]


def test_new_cover_and_second_insertion_between_exact_matches(monkeypatch):
    monkeypatch.setattr(align, "_fingerprint", lambda page, cancel: (page, page.upper(), None))
    assert collect("LABR", "xLyabR") == [(None, 0), (0, 1), (None, 2), (1, 3), (2, 4), (3, 5)]


def test_changed_first_sheet_and_new_cover_have_ambiguous_order(monkeypatch):
    monkeypatch.setattr(align, "_fingerprint", lambda page, cancel: (page, page.upper(), None))
    exact = set()
    # Only B and C can be identified. A might correspond to either z or y.
    pairs = list(align.pairs("ABC", "zybc", Event(), None, anchors_out=exact))
    assert pairs == [(0, 0), (None, 1), (1, 2), (2, 3)]
    assert not exact


def test_unassessable_pages_are_positional_and_never_match_each_other():
    with edition("_A") as left, edition("B_A") as right:
        for page in (left[0], right[1]):
            page.set_mediabox(pdf.Rect(0, 0, 2_000_001, 200))
        assert collect(left, right) == [(0, 0), (None, 1), (1, 2)]


def test_uniform_dark_masks_do_not_suggest_correspondence():
    with edition("AB") as left, edition("ZAB") as right:
        for doc, offset in ((left, 0), (right, 1)):
            for i, shades in enumerate(((70, 110), (135, 180))):
                page = doc[i + offset]
                for side in range(2):
                    gray = shades[side ^ offset] / 255
                    rect = pdf.Rect(120 * side, 0, 120 * (side + 1), 80)
                    page.draw_rect(rect, color=None, fill=(gray, gray, gray))
                assert align._fingerprint(page, Event())[2] is None
        assert collect(left, right) == [(0, 0), (1, 1), (None, 2)]


def test_near_match_needs_a_margin_and_support(monkeypatch):
    masks = [0xFFFF0000 << i for i in range(6)]
    left = {i: (0, bits) for i, bits in enumerate(masks)}
    right = dict(left)
    assert not list(align._similar(left, right, 0, 0, 6, 6, Event()))
    cancel = Event()
    cancel.set()
    with pytest.raises(InterruptedError):
        list(align._similar(left, right, 0, 0, 6, 6, cancel))
    monkeypatch.setattr(align, "_MAX_DISTANCES", 5)
    monkeypatch.setattr(align, "_similar", lambda *args: pytest.fail("Exceeded comparison budget"))
    assert list(align._with_bodies([(2, 3)], {}, {}, Event(), left, right)) == [(2, 3)]


def test_longest_chain_wins_instead_of_greedy_first_match(monkeypatch):
    monkeypatch.setattr(align, "_fingerprint", lambda page, cancel: (page, page, None))
    assert collect("ABCD", "BCDA") == [(0, None), (1, 0), (2, 1), (3, 2), (None, 3)]
    # Check every order against an independent longest-common-subsequence table.
    left = "ABCDE"
    for right in permutations(left):
        row = [0] * (len(right) + 1)
        for a in left:
            old, row = row, [0]
            for i, b in enumerate(right):
                row.append(old[i] + 1 if a == b else max(old[i + 1], row[-1]))
        matches = sum(
            left[i] == right[j] for i, j in collect(left, right) if i is not None and j is not None
        )
        assert matches == row[-1]


def test_exact_limit_and_rejection_before_rendering(monkeypatch):
    monkeypatch.setattr(align, "_fingerprint", lambda page, cancel: (page, page, None))
    assert len(collect(range(10_000), range(10_000))) == 10_000
    assert collect([], range(3)) == [(None, 0), (None, 1), (None, 2)]
    for a, b in ((10_001, 1), (1, 10_001)):
        with pytest.raises(ValueError, match="10,000"):
            list(align.pairs(range(a), range(b), Event(), pytest.fail))


@pytest.mark.parametrize("when", [0, 1, 3, 4])
def test_cancel_during_either_document_or_last_report(monkeypatch, when):
    clock = iter(range(20))
    monkeypatch.setattr(align, "monotonic", lambda: next(clock))
    cancel = Event()
    visits = []

    def stop(done, total):
        assert total == 4
        visits.append(done)
        if done == when:
            cancel.set()

    with edition("AB") as left, edition("BA") as right, pytest.raises(InterruptedError):
        next(align.pairs(left, right, cancel, stop))
    assert visits == list(range(when + 1))


def test_cancel_in_positional_gap_and_propagate_unexpected_failure(monkeypatch):
    cancel = Event()
    with edition("ABC") as left, edition("DF") as right:
        rows = align.pairs(left, right, cancel, None)
        assert next(rows) == (0, 0)
        cancel.set()
        with pytest.raises(InterruptedError):
            next(rows)

        def fail(page, cancel):
            raise OSError("Read error")

        monkeypatch.setattr(align, "_fingerprint", fail)
        with pytest.raises(OSError, match="Read error"):
            list(align.pairs(left, right, Event(), None))
