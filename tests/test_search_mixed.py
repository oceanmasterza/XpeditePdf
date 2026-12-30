"""Cross-check mixed dossier hits and every rectangle through search continuations."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest

from benchmarks.search_mixed import Probe, check, digest, generate, native, page_sets, probes
from core.engine import Session


@pytest.fixture(scope="module")
def dossier(tmp_path_factory):
    path = generate(tmp_path_factory.mktemp("dossier"), sections=4)
    before = digest(path)
    yield path
    assert digest(path) == before


def find(session, reference, probe, sliced=False):
    expected = native(reference, probe)
    offset = 0
    cancel = Event()
    while True:
        found = session.find(
            probe.start,
            probe.query,
            probe.direction,
            cancel,
            lambda *_: None,
            offset=offset,
            slice_ms=0.0001 if sliced else None,
        )
        if "resume" not in found:
            check(probe, found, expected)
            return offset
        assert sliced and offset < found["resume"] <= found["total"] == len(reference)
        offset = found["resume"]


@pytest.mark.parametrize("sliced", [False, True])
def test_first_then_repeated_near_end_queries(dossier, sliced):
    with closing(Session(dossier)) as session, pdf.open(dossier) as reference:
        first, *rest = probes(len(reference))
        offset = find(session, reference, first, sliced)
        assert bool(offset) == sliced
        for probe in rest:
            find(session, reference, probe, sliced)


@pytest.mark.parametrize("slice_ms", [None, 0.0001])
def test_complete_page_lists_with_and_without_slicing(dossier, slice_ms):
    with closing(Session(dossier)) as session, pdf.open(dossier) as reference:
        for probe in page_sets(len(reference)):
            expected = native(reference, probe)
            offset = 0
            pages = []
            while True:
                part = session.find(
                    5,
                    probe.query,
                    -1,
                    Event(),
                    lambda *_: None,
                    offset=offset,
                    slice_ms=slice_ms,
                    all_pages=True,
                )
                end = part.get("resume", len(reference))
                assert offset < end <= part["total"] == len(reference)
                assert part["pages"] == [p for p in probe.pages if offset <= p < end]
                pages.extend(part["pages"])
                if "resume" not in part:
                    break
                offset = end
            check(probe, dict(pages=pages, total=part["total"]), expected)


@pytest.mark.parametrize("section", range(4))
def test_dense_cropped_and_mixed_script_pages_after_full_miss(dossier, section):
    with closing(Session(dossier)) as session, pdf.open(dossier) as reference:
        find(session, reference, Probe("preload", "ZZ-absent", None, 0))
        base = section * 8
        for relative, query, rectangles in [
            (4, "Cartridge", 54),
            (4, "03/06/2026", 54),
            (4, f"[{section:03d}-52]", 1),
            (4, "1,234.00", 1),
            (6, "café", 1),
            (6, "revisión", 1),
            (6, "設備", 1),
            (7, "R&D", 1),
            (7, "++", 1),
            (7, "[PUMP/03]", 1),
            (7, "trans- former", 2),
        ]:
            index = base + relative
            assert reference[index].rotation == section * 90
            find(session, reference, Probe("rotated", query, index, rectangles, start=index))
        # The scan between the invoice and translation sheet contains only pixels.
        assert not reference[base + 5].get_text()
        find(session, reference, Probe("reverse", "Cartridge", base + 4, 54, base + 5, -1))
