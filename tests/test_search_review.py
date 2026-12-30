"""Independent differential checks against uncached Page.search_for results."""

from contextlib import closing
from pathlib import Path
from threading import Event

import pymupdf as pdf
import pytest
import reportlab

from core.engine import Session
from core.search import PageIndex
from tests.ocr.test_range import mixed_pdf


def ignore(*args):
    pass


def oracle(doc, start, query, direction, offset=0):
    """Reproduce the pre-index scan, including every rotated hit rectangle."""
    for step in range(offset, len(doc)):
        i = (start + direction * step) % len(doc)
        page = doc[i]
        hits = [list(box * page.rotation_matrix) for box in page.search_for(query)]
        if hits:
            return dict(index=i, hits=hits)
    return dict(hits=[])


def check(session, query, start=0, direction=1, offset=0, **opts):
    expected = oracle(session.doc, start, query, direction, offset)
    while True:
        actual = session.find(start, query, direction, Event(), ignore, offset=offset, **opts)
        if "resume" not in actual:
            assert actual == expected, (query, start, direction, offset)
            return actual
        assert offset < actual["resume"] <= actual["total"] == len(session.doc)
        offset = actual["resume"]


def fixture(path):
    with pdf.open() as doc:
        doc.new_page()
        page = doc.new_page(width=450, height=300)
        page.insert_text((25, 50), "Alpha    word.\nnext DATA-11 [pump]/R&D C++")
        page.insert_text((25, 135), "hy-\nphenated word", lineheight=1.15)
        page.insert_text((25, 235), "echo Echo ECHO 01/09/2026 1,250.00")
        page = doc.new_page(width=450, height=300)
        page.insert_text((25, 30), "Outside")
        page.insert_text((20, 135), "CLIPPED-edge visible")
        page.insert_text((50, 200), "GhostLayer", render_mode=3)
        page.set_cropbox(pdf.Rect(37, 72, 393, 280))
        page.set_rotation(90)
        page = doc.new_page(width=450, height=300)
        font = str(Path(reportlab.__file__).parent / "fonts" / "Vera.ttf")
        page.insert_text(
            (16, 35),
            "Éclair café ofﬁce ﬁle ﬂower non\u00a0breaking",
            fontfile=font,
            fontname="Vera",
        )
        page.insert_text((25, 90), "東京 公園", fontname="china-s")
        page.set_rotation(180)
        page = doc.new_page(width=450, height=300)
        page.insert_text((25, 90), "echo North-Wing +44 (0) 123")
        mark = page.add_freetext_annot(pdf.Rect(30, 120, 280, 180), "CommentOnly")
        mark.set_flags(pdf.PDF_ANNOT_IS_NO_VIEW)
        mark.update()
        page.set_rotation(270)
        doc.new_page().insert_text((25, 130), r"literal \u00a0 path C:\tmp\42")
        doc.save(path)
    return path


@pytest.fixture
def mixed(tmp_path):
    path = fixture(tmp_path / "search.pdf")
    before = path.read_bytes()
    with closing(Session(path)) as session:
        yield session
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "queries",
    [
        ["Alpha word", "WORD. next", "word.\nnext", "alpha\tword", "  next", "Alpha    word."],
        ["DATA-11", "DATA11", "[pump]", "R&D", "C++", "+", "/", "1,250.00", "01/09/2026"],
        ["hyphenated", "hy-", "phenated", "hy-\nphenated", "hy- phenated", "hy"],
        ["Éclair", "éclair", "café", "ofﬁce", "ﬁle", "file", "ﬂower", "flower", "東京"],
        ["non breaking", r"literal \u00a0", r"C:\tmp\42", "literal non", "PHENATED"],
        ["Outside", "CLIPPED", "edge visible", "GhostLayer", "CommentOnly", "echo", "North-Wing"],
    ],
)
def test_different_queries_after_full_index(mixed, queries):
    assert not check(mixed, "absent-before-all-probes")["hits"]
    for query in queries:
        check(mixed, query)
        check(mixed, query, start=5, direction=-1)
        check(mixed, query, start=2, direction=1, offset=1)


def test_control_hits_are_real_and_rotation_matches(mixed):
    # Guard against accidentally replacing a tricky positive fixture with a miss.
    assert len(check(mixed, "echo")["hits"]) == 3
    assert len(check(mixed, "word. next")["hits"]) == 2
    assert not check(mixed, "Outside")["hits"]
    for term, index in [
        ("edge visible", 2),
        ("GhostLayer", 2),
        ("non breaking", 3),
        ("ﬁle", 3),
        ("東京", 3),
        ("North-Wing", 4),
    ]:
        assert check(mixed, term)["index"] == index


def test_wrap_partial_offset_slice_and_cancellation(mixed):
    assert check(mixed, "echo", start=0, direction=-1, slice_ms=0.0001)["index"] == 4
    assert check(mixed, "echo", start=5, direction=1, slice_ms=0.0001)["index"] == 1
    assert check(mixed, "echo", start=4, direction=-1, offset=1)["index"] == 1
    assert not check(mixed, "noresult", slice_ms=0.0001)["hits"]
    cancel = Event()
    with pytest.raises(InterruptedError):
        mixed.find(0, "never-here", 1, cancel, lambda *_: cancel.set())
    with pytest.raises(InterruptedError):
        mixed.find(2, "GhostLayer", -1, cancel, ignore)
    assert check(mixed, "GhostLayer", start=0, direction=-1)["index"] == 2


@pytest.mark.parametrize("phase", ["final progress", "native hit", "slice"])
def test_last_page_cancellation_before_return(tmp_path, monkeypatch, phase):
    path = tmp_path / "one.pdf"
    with pdf.open() as doc:
        doc.new_page().insert_text((20, 40), "present")
        doc.save(path)
    cancel = Event()
    # An impossible first-visit query can now skip matching after extraction.
    # Interrupt the shared extraction step in the slice case, still interrupt the
    # matcher in the hit case, and use progress on the last-page miss.
    owner, method = (PageIndex, "_extract") if phase == "slice" else (pdf.TextPage, "search")
    native = getattr(owner, method)

    def search(*args, **kwargs):
        result = native(*args, **kwargs)
        if phase != "final progress":
            cancel.set()
        return result

    def progress(done, total):
        assert (done, total) == (1, 1)
        cancel.set()

    monkeypatch.setattr(owner, method, search)
    with closing(Session(path)) as session:
        query = "present" if phase == "native hit" else "missing"
        duration = 0.0001 if phase == "slice" else None
        with pytest.raises(InterruptedError):
            session.find(0, query, 1, cancel, progress, slice_ms=duration)
        assert cancel.is_set()


def test_boundary_clipping_and_nonprinting_content(tmp_path):
    path = tmp_path / "edges.pdf"
    with pdf.open() as doc:
        for angle in (0, 90, 180, 270):
            page = doc.new_page(width=330, height=220)
            page.insert_text((8, 48), "LeftEdgeProbe")
            page.insert_text((250, 72), "RightEdgeProbe")
            page.insert_text((85, 130), "InvisibleProbe", render_mode=3)
            page.insert_text((85, 153), "WhiteProbe", color=(1, 1, 1))
            page.insert_text((85, 171), "OpacityProbe", fill_opacity=0)
            page.insert_text((40, 200), "ClippedProbe")
            xref = page.get_contents()[-1]
            doc.update_stream(xref, b"q 0 0 2 2 re W n\n" + doc.xref_stream(xref) + b"\nQ")
            page.set_cropbox(pdf.Rect(29, 18, 302, 210))
            page.set_rotation(angle)
        doc.save(path)
    with closing(Session(path)) as session:
        assert not check(session, "AbsentWarmup")["hits"]
        for page in range(4):
            for probe in (
                "Edge",
                "Right",
                "Left",
                "Probe",
                "Clipped",
                "Opacity",
                "Invisible",
                "White",
            ):
                check(session, probe, start=page, direction=-1)
            assert check(session, "WhiteProbe", start=page)["index"] == page


def test_manually_added_term_replaces_negative_index_entry(session, source):
    before = source.read_bytes()
    assert not check(session, "school")["hits"]
    box = next(w[:4] for w in session.render(1, 1)[0]["words"] if w[4] == "library")
    session.edit("replace", 1, Event(), ignore, rects=[box], value="school")
    assert check(session, "SCHOOL", start=2, direction=-1)["index"] == 1
    assert check(session, "library", start=1)["index"] == 2
    session.edit("undo", 1, Event(), ignore)
    assert not check(session, "school")["hits"]
    session.edit("redo", 1, Event(), ignore)
    assert check(session, "school")["index"] == 1
    session.edit("move", 1, Event(), ignore, target=0)
    assert check(session, "school", start=2)["index"] == 0
    session.edit("rotate", 0, Event(), ignore, angle=90)
    assert check(session, "school")["index"] == 0
    session.edit("duplicate", 0, Event(), ignore)
    assert check(session, "school", start=2, direction=-1)["index"] == 1
    session.edit("delete", 0, Event(), ignore)
    assert check(session, "school", start=2, direction=-1)["index"] == 0
    session.edit("delete", 0, Event(), ignore)
    assert not check(session, "school")["hits"]
    session.edit("append", 0, Event(), ignore, path=str(source))
    assert check(session, "report 2", start=2)["index"] == 3
    assert before == source.read_bytes()


def test_added_ocr_on_blank_indexed_scans_and_replay(tmp_path):
    path = mixed_pdf(tmp_path / "scans.pdf")
    before = path.read_bytes()
    with closing(Session(path)) as session:
        assert not check(session, "invoice")["hits"]
        session.edit("ocr_range", 0, Event(), ignore, last=4, language="eng")
        assert check(session, "Invoice number", start=0)["index"] == 1
        assert check(session, "7821", start=0, direction=-1)["index"] == 3
        session.edit("undo", 0, Event(), ignore)
        assert not check(session, "Invoice number")["hits"]
        session.edit("redo", 0, Event(), ignore)
        assert check(session, "invoice", start=2)["index"] == 3
    assert before == path.read_bytes()
