"""Synthetic mixed scans distinguish recognition errors from missing coverage."""

import os
from types import SimpleNamespace

import pytest
from PIL import ImageChops

from benchmarks.mixed_scan_audit import _degrade, _search, audit, quality
from benchmarks.ocr_range import ledger


def test_metrics_normalize_spacing_but_keep_case_and_digit_errors():
    score = quality("Box 100", "box\n  108")
    assert score == dict(
        chars=7, tokens=2, char_errors=2, word_errors=2, cer=round(2 / 7, 6), wer=1
    )
    assert quality("Box 100", "")["wer"] == 1


def test_search_distinguishes_a_wrong_page_from_an_extra_hit():
    truth = {
        n: f"Invoice number {n} " + " ".join(f"Item {i} contained {n}" for i in range(6))
        for n in (1, 2)
    }

    def find(index, phrase, direction, cancel, progress, *, all_pages):
        assert all_pages
        if phrase == "Invoice number 1":
            return dict(total=2, pages=[1])
        if phrase == "Invoice number 2":
            return dict(total=2, pages=[0, 1])
        return dict(total=2, pages=[int(phrase[-1]) - 1])

    result = _search(SimpleNamespace(find=find), truth)
    assert result["clean"]["missed"] == ["Invoice number 1"]
    assert result["clean"]["wrong_pages"] == {"Invoice number 1": [2]}
    assert result["noisy"]["matched"] == 7 and not result["noisy"]["missed"]
    assert result["noisy"]["wrong_pages"] == {"Invoice number 2": [1]}


@pytest.mark.skipif(os.name != "nt", reason="Windows ledger fonts")
def test_noise_is_repeatable_and_changes_the_raster():
    image, _ = ledger(2)
    with image, _degrade(image) as first, _degrade(image) as second:
        assert ImageChops.difference(image, first).getbbox()
        assert ImageChops.difference(first, second).getbbox() is None


@pytest.mark.skipif(os.name != "nt", reason="Windows offline OCR runtime")
def test_range_ocr_distinguishes_partial_text_from_a_complete_index():
    previous = os.environ["LOCALAPPDATA"]
    result = audit()
    assert os.environ["LOCALAPPDATA"] == previous
    assert result["report"]["recognized"] == [1, 2]
    assert result["report"]["existing"] == [3, 4, 5, 6]
    assert result["report"]["mixed"] == [3, 4, 5]
    assert "unclassified" not in result["report"]
    assert result["skipped_missing_body_pages"] == [3, 4]
    assert result["report"]["blank"] == []
    assert result["skipped_missing_body_count"] == 2
    assert [result["cases"][n - 1] for n in result["skipped_missing_body_pages"]] == [
        "visible_footer",
        "hidden_fragment",
    ]
    assert set(result["quality"]) == {"clean", "noisy"}
    clean = result["quality"]["clean"]
    assert clean["cer"] == clean["wer"] == 0
    noisy = result["quality"]["noisy"]
    assert noisy["chars"] > 450 and noisy["tokens"] >= 75
    assert noisy["cer"] <= 0.02 and noisy["wer"] <= 0.1
    search = result["reopened_search"]
    assert set(search) == set(result["cases"])
    assert all(s["queries"] == 7 and not s["wrong_pages"] for s in search.values())
    for case in ("clean", "indexed_scan", "digital"):
        assert search[case]["matched"] == 7
    for case in ("visible_footer", "hidden_fragment"):
        assert search[case]["matched"] == 0
    assert search["noisy"]["matched"] >= 6
    assert "Invoice number 8202" not in search["noisy"]["missed"]
