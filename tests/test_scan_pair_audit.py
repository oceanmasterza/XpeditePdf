"""Distinguish reliable pairing, changed pixels, and ambiguous repeated scans."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from PIL import ImageChops

from benchmarks.scan_pair_audit import CASES, DOUBLE_INSERT, Case, _form, _scan, audit, score


@pytest.mark.skipif(os.name != "nt", reason="Windows selected-file identity")
@pytest.mark.parametrize("case", CASES, ids=lambda item: item.name)
def test_suggested_pairs_against_source_identity(tmp_path, case):
    with TemporaryDirectory(dir=tmp_path) as folder:
        result = audit(Path(folder), case)
    assert result["shared"] == 5
    assert result["correct"] >= result["positional"]
    assert result["missed"] == result["wrong"]
    if case.working == "ABCDE":
        assert result["correct"] == 5
    else:
        # The three distinct surrounding forms must survive ambiguous templates.
        assert result["correct"] >= 3
        assert result["with_known_pair"]["correct"] == 5
    codes = result["codes"]
    assert codes.count("S") == 1 and "W" not in codes
    if case.name == "exact":
        assert codes == "S====="
    elif case.name == "repeat":
        # Original and inserted copies have no visible identity. Never imply
        # that matching pixels confirmed the identity of those two sheets.
        assert codes.count("=") == 3 and codes.count("R") == 2
    else:
        assert codes.count("D") == 5


@pytest.mark.parametrize("offset", [(1, 0), (-2, 2)])
def test_source_offsets_without_wrapped_edges(offset):
    case = Case("shift", "FABCDE", offset=offset)
    with _scan(case, "B", 1, False) as a, _scan(case, "B", 2, True) as b:
        assert ImageChops.difference(a, b).getbbox()
        x, y = offset
        assert (
            ImageChops.difference(a, b.crop((x, y, b.width + x, b.height + y)))
            .crop((4, 4, a.width - 4, a.height - 4))
            .getbbox()
            is None
        )
        assert b.crop((0, 0, 16, b.height)).getextrema() == (255, 255)


def test_gauge_edit_changes_only_the_printed_reading():
    with _form("D", False) as a, _form("D", True) as b:
        x, y, right, bottom = ImageChops.difference(a, b).getbbox()
        # Reading 148 to 178 at station 07. Only the middle digit changes.
        assert 408 <= x < right <= 428 and 629 <= y < bottom <= 658


def test_identical_artwork_does_not_substitute_for_identity():
    case = Case("blank", "zxy", "xy")
    left, right = [b"same"] * 2, [b"same"] * 3
    wrong = score(case, "RRS", left, right)
    assert wrong["ambiguous_wrong"] == wrong["wrong"] == 2
    assert score(case, "SRR", left, right)["correct"] == 2
    with pytest.raises(AssertionError, match="Wrong identity"):
        score(case, "==S", left, right)
    with pytest.raises(AssertionError, match="Repeated exact match"):
        score(case, "S==", left, right)


@pytest.mark.skipif(os.name != "nt", reason="Windows selected-file identity")
def test_two_repeated_runs_retain_warnings_even_with_external_pairing(tmp_path):
    with TemporaryDirectory(dir=tmp_path) as folder:
        result = audit(Path(folder), DOUBLE_INSERT, second=4)
    assert result["shared"] == 8
    assert result["with_both_pairs"]["correct"] == 8
    assert result["with_both_pairs"]["codes"] == "=SRR=SRR=="
