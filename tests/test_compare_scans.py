"""Known sheet identities survive scanning, but renumbering can remove every anchor."""

import os
from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader

from benchmarks.compare_documents import digests
from benchmarks.compare_scans import DATE, FOLIO, SIZE, generate, oracle, score
from core import compare, compare_align
from core.compare_pixels import assess
from core.engine import Session

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows selected-file identity")


@pytest.fixture(scope="module")
def scans(tmp_path_factory):
    paths = generate(tmp_path_factory.mktemp("compare-scans"))
    original = digests(paths)
    for path in paths:
        with closing(PdfReader(path, strict=True)) as doc:
            for page in doc.pages:
                (ref,) = page["/Resources"]["/XObject"].values()
                image = ref.get_object()
                assert image["/Subtype"] == "/Image"
                assert (image["/Width"], image["/Height"]) == SIZE
                space = image["/ColorSpace"]
                assert space == "/DeviceGray" or (
                    space[0] == "/ICCBased" and space[1].get_object()["/N"] == 1
                )
                assert not page.extract_text()
    yield paths
    assert digests(paths) == original


def regions(data):
    # Scale the worker's preview coordinates to the 612 x 792 pt sheet.
    width, height = data["left"]
    assert data["left"] == data["right"] and height == 1536
    found = set()
    for x0, y0, x1, y1 in data["boxes"]:
        for key, (x, y, r, b) in (("date", DATE), ("folio", FOLIO)):
            if x <= x0 * 612 / width < x1 * 612 / width <= r and (
                y <= y0 * 792 / height < y1 * 792 / height <= b
            ):
                found.add(key)
                break
        else:
            pytest.fail("Difference outside the printed number regions")
    return found


def test_inserted_cover_and_single_digit_schedule_change(scans):
    before, after, _ = scans
    assert oracle((before, after), False) == [(1, "date")]
    with closing(Session(before)) as session:
        state = session.state()
        args = dict(revision=0, path=after)
        report = compare.scan(session, Event(), None, align=True, **args)
        assert report["codes"] == "S=D="
        assert score(report["codes"]) == dict(correct=3, wrong=0, missed=0)
        data, raster = compare.preview(
            session, Event(), **args, stamp=report["stamp"], index=2, code="D", pair=[1, 2]
        )
        assert data["pair"] == [1, 2] and raster.height == 1536
        assert regions(data) == {"date"}
        assert session.state() == state and not session.doc.is_dirty
    with closing(Session(after)) as session:
        inverse = compare.scan(session, Event(), None, revision=0, path=before, align=True)
        assert inverse["codes"] == "W=D="


def test_changed_printed_folios_never_hide_a_finding(scans):
    before, _, numbered = scans
    truth = oracle((before, numbered), True)
    assert truth == [(0, "folio"), (1, "date"), (1, "folio"), (2, "folio")]
    with closing(Session(before)) as session:
        report = compare.scan(session, Event(), None, revision=0, path=numbered, align=True)
        assert report["codes"] == "SDDD"
        assert score(report["codes"])["correct"] == 3
        with pdf.open(numbered) as disk:
            for i in range(3):
                code, data, _ = assess(session.doc[i], disk[i + 1], Event(), preview=True)
                assert code == "D"
                assert regions(data) == {label for index, label in truth if index == i}
    with closing(Session(numbered)) as session:
        assert (
            compare.scan(session, Event(), None, revision=0, path=before, align=True)["codes"]
            == "WDDD"
        )


def test_displaced_scans_keep_full_frame_differences(tmp_path):
    before, _, _, shifted = generate(tmp_path, offset_control=True)
    for a, b, expected in ((before, shifted, "SDDD"), (shifted, before, "WDDD")):
        with closing(Session(a)) as session:
            report = compare.scan(session, Event(), None, revision=0, path=b, align=True)
            assert report["codes"] == expected


def test_cancel_large_scan_in_middle_and_retry(scans, monkeypatch):
    before, after, _ = scans
    cancel = Event()
    seen = []

    def stop(done, total):
        seen.append((done, total))
        if 0 < done < total:
            cancel.set()

    with closing(Session(before)) as session:
        args = dict(revision=0, path=after, align=True)
        with monkeypatch.context() as clock, pytest.raises(InterruptedError):
            ticks = iter(range(100))
            clock.setattr(compare, "monotonic", lambda: next(ticks))
            clock.setattr(compare_align, "monotonic", lambda: next(ticks))
            compare.scan(session, cancel, stop, **args)
        assert seen[0] == (0, 14) and seen[-1][0] < 14
        with after.open("r+b"):
            pass
        assert compare.scan(session, Event(), None, **args)["codes"] == "S=D="
