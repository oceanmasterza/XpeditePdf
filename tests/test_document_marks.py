"""Whole-document marks return a single complete, ordered list or an error."""

import os
from contextlib import closing
from itertools import repeat
from threading import Event

import pymupdf as pdf
import pytest

from core import mark_review, page_source
from core.engine import Session
from tests.test_page_source import STOP, Script
from tests.test_page_source import linked_manual as linked_manual
from tests.test_page_source import manual as manual
from tests.test_page_source import opened as opened
from tests.test_password_worker import specimen, submit
from tests.test_sticky_cases import COMMENT

LIST = dict(action="document_marks")


def notes(path, *comments):
    with pdf.open() as doc:
        for comment in comments:
            doc.new_page().add_text_annot((36, 40), comment)
        doc.save(path)
    return path


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("kind", ["highlight", "underline", "strikeout", "squiggly"])
def test_padding_alone_never_exposes_cropped_markup(tmp_path, rotation, kind):
    path = tmp_path / "Crop.pdf"
    with pdf.open() as doc:
        doc.new_page()
        for end in (39, 40, 41):
            page = doc.new_page(width=200, height=250)
            item = getattr(page, f"add_{kind}_annot")(pdf.Rect(10, 80, end, 110))
            item.set_info(content=f"Edge {end}")
            # Imported appearance padding overlaps the crop even with every
            # marked point outside the sheet or exactly on the cut line.
            doc.xref_set_key(item.xref, "Rect", "[5 130 52 180]")
            page.set_cropbox(pdf.Rect(40, 50, 180, 210))
            page.set_rotation(rotation)
            doc.xref_set_key(page.xref, "UserUnit", "2")
        doc.save(path)
    with closing(Session(path)) as session:
        for index in (1, 2, 3):
            page = session.doc[index]
            annotation = next(page.annots())
            assert page.rect.intersects(pdf.Rect(pdf.mupdf.pdf_bound_annot(annotation.this)))
        assert not session.marks(1, Event())["marks"]
        assert not session.marks(2, Event())["marks"]
        (visible,) = session.marks(3, Event())["marks"]
        assert visible["comment"] == "Edge 41"
        assert mark_review.document_marks(session, Event(), None)["rows"] == [
            [3, visible["kind"], "Edge 41"]
        ]
        for index, direction, expected in [(0, 1, 3), (3, -1, None)]:
            assert mark_review.find_marks(session, index, direction, Event(), lambda *_: None) == {
                "index": expected
            }


def test_quad_intersection_handles_skew_crossing_and_multiple_quads(tmp_path):
    path = tmp_path / "Quads.pdf"
    outside = "10 60 60 10 12 62 62 12"  # bounding box reaches corner, actual diamond does not
    crossing = "10 80 190 80 10 90 190 90"
    inside = "80 130 120 130 120 140 80 140"  # perimeter order
    with pdf.open() as doc:
        page = doc.new_page(width=200, height=200)
        for label, quads in [
            ("outside", outside),
            ("crossing", crossing),
            ("second", outside + " " + inside),
            ("invalid", "80 120 120"),
            ("empty", "80 80 81 81 82 82 83 83"),
        ]:
            item = page.add_highlight_annot(pdf.Rect(10, 20, 190, 170))
            item.set_info(content=label)
            doc.xref_set_key(item.xref, "QuadPoints", f"[{quads}]")
        page.set_cropbox(pdf.Rect(40, 40, 160, 160))
        doc.save(path)
    assert Script(path, LIST, STOP).run()[1]["data"]["rows"] == [
        [0, "Highlight", "crossing"],
        [0, "Highlight", "second"],
    ]


def test_document_order_matches_review_including_uncommented_ink_and_highlight(
    tmp_path, monkeypatch
):
    path = tmp_path / "Annotations.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        note = page.add_text_annot((32, 260), COMMENT)
        note.set_info(title="Private author")
        doc.xref_set_key(note.xref, "NM", "(Private ID)")
        page.add_highlight_annot(pdf.Rect(30, 28, 80, 46))
        for flag in (1, 2, 32):
            page.add_text_annot((40, 55), "Hidden").set_flags(flag)
        reply = page.add_text_annot((38, 166), "Reply")
        doc.xref_set_key(reply.xref, "IRT", f"{note.xref} 0 R")
        layer = doc.add_ocg("Layer")
        conditional = page.add_text_annot((20, 160), "Layer")
        doc.xref_set_key(conditional.xref, "OC", f"{layer} 0 R")
        page.add_text_annot((900, 900), "Outside")
        page.add_rect_annot((80, 220, 150, 240))
        doc.new_page()
        page = doc.new_page(width=200, height=250)
        for x in (36, 43):
            page.add_ink_annot([[[x, 100], [x, 116]]])
        page.set_cropbox(pdf.Rect(40, 50, 180, 210))
        page.set_rotation(270)
        page = doc.new_page()
        for name in ("underline", "strikeout", "squiggly"):
            getattr(page, f"add_{name}_annot")(pdf.Rect(40, 50, 180, 75)).set_info(content="Same")
        doc.save(path)
    original = path.read_bytes()
    with closing(Session(path)) as session:
        expected = [
            [i, item["kind"], item["comment"]]
            for i in range(len(session.doc))
            for item in session.marks(i, Event())["marks"]
        ]
        assert expected == [
            [0, "Text", COMMENT],
            [0, "Highlight", ""],
            [2, "Ink", ""],
            [3, "Underline", "Same"],
            [3, "StrikeOut", "Same"],
            [3, "Squiggly", "Same"],
        ]
    monkeypatch.setattr(mark_review, "project", pytest.fail)
    monkeypatch.setattr(pdf.Page, "annot_xrefs", pytest.fail)
    monkeypatch.setattr(pdf.Annot, "info", property(pytest.fail))
    assert Script(path, LIST, STOP).run()[1:] == [dict(data={"rows": expected}, pixels=False)]
    assert path.read_bytes() == original


def test_current_edits_and_undo_are_included_without_identifiers(source):
    job = Script(
        source,
        LIST,
        dict(action="edit", kind="note", index=1, point=[55, 65], comment="Draft"),
        LIST,
        dict(action="edit", kind="undo", index=1),
        LIST,
        STOP,
    )
    assert [r["data"] for r in job.run()[1::2]] == [
        {"rows": []},
        {"rows": [[1, "Text", "Draft"]]},
        {"rows": []},
    ]


def test_copy_permission_and_authentication(tmp_path):
    path = tmp_path / "Restricted.pdf"
    with pdf.open() as doc:
        doc.new_page().add_text_annot((36, 36), "Private")
        doc.save(path, encryption=pdf.PDF_ENCRYPT_AES_256, owner_pw="author", permissions=0)
    assert "restricts copying" in Script(path, LIST, STOP).run()[-1]["error"]
    path, value, _ = specimen(tmp_path, "owner")
    assert "reading only" in Script(path, submit(value), LIST, STOP).run()[-1]["error"]


@pytest.mark.parametrize("limit,comment", [(50_000, ""), (2000, "📌" * 1000)])
def test_complete_row_and_unicode_character_limits(tmp_path, monkeypatch, limit, comment):
    # Repeat a real annotation to exercise both full budgets without generating
    # tens of thousands of synthetic PDF appearance streams.
    path = notes(tmp_path / "Limit.pdf", comment)
    visible = mark_review._visible
    count = limit

    def many(page, cancel):
        yield from repeat(next(visible(page, cancel)), count)

    monkeypatch.setattr(mark_review, "_visible", many)
    with closing(Session(path)) as session:
        result = mark_review.document_marks(session, Event(), None)
        assert len(result["rows"]) == limit
        assert result["rows"][-1] == [0, "Text", comment]
    count += 1
    (reply,) = Script(path, LIST, STOP).run()[1:]
    assert reply.keys() == {"error"} and "Review one page" in reply["error"]


def test_character_budget_spans_pages_and_empty_marks_still_fit(tmp_path, monkeypatch):
    path = notes(tmp_path / "Budget.pdf", "A📌", "名", "")
    monkeypatch.setattr(mark_review, "MAX_MARK_CHARS", 3)
    assert Script(path, LIST, STOP).run()[1]["data"]["rows"] == [
        [0, "Text", "A📌"],
        [1, "Text", "名"],
        [2, "Text", ""],
    ]
    monkeypatch.setattr(mark_review, "MAX_MARK_CHARS", 2)
    assert "error" in Script(path, LIST, STOP).run()[1]


@pytest.mark.parametrize(
    "value",
    [
        "<610062>",
        "<FEFF004100>",
        "<FEFF004100000042>",
        "<FFFE410000004200>",
        "<FEFFD800>",
        "<FEFFD8000041>",
        "<EFBBBFFFFF>",
        "123",
    ],
)
def test_malformed_comment_cannot_publish_a_prefix(tmp_path, value):
    path = tmp_path / "Damaged.pdf"
    with pdf.open() as doc:
        doc.new_page().add_text_annot((32, 55), "First")
        page = doc.new_page()
        item = page.add_text_annot((32, 55), "Second")
        doc.xref_set_key(item.xref, "Contents", value)
        doc.save(path)
    (reply,) = Script(path, LIST, STOP).run()[1:]
    assert reply.keys() == {"error"} and "No partial list" in reply["error"]


@pytest.mark.parametrize("encoding", ["utf-16-be", "utf-16-le", "utf-8"])
def test_encoded_comments_match_single_page_review(tmp_path, encoding):
    path = tmp_path / "Encoded.pdf"
    text = "café 日文 追加 📌"
    value = ("\ufeff" + text).encode(encoding)
    with pdf.open() as doc:
        page = doc.new_page()
        item = page.add_text_annot((32, 55), "Old")
        doc.xref_set_key(item.xref, "Contents", f"<{value.hex()}>")
        doc.save(path)
    job = Script(path, LIST, dict(action="marks", index=0), STOP)
    summary, review = job.run()[1:]
    assert summary["data"] == {"rows": [[0, "Text", text]]}
    assert review["data"]["marks"][0]["comment"] == text


@pytest.mark.parametrize("at", [0, 1, 3])
def test_cancel_before_during_or_after_search(session, monkeypatch, at):
    clock = iter(range(20))
    monkeypatch.setattr(mark_review, "monotonic", lambda: next(clock))
    cancel, seen = Event(), []

    def progress(done, total):
        assert total == 3
        seen.append(done)
        if done == at:
            cancel.set()

    with pytest.raises(InterruptedError):
        mark_review.document_marks(session, cancel, progress)
    assert seen == list(range(at + 1))


def test_recheck_source_after_final_callback(session, monkeypatch):
    def changed():
        raise RuntimeError("Source changed")

    def progress(done, total):
        if done == total:
            monkeypatch.setattr(session, "unchanged", changed)

    with pytest.raises(RuntimeError, match="Source changed"):
        mark_review.document_marks(session, Event(), progress)


@pytest.mark.skipif(os.name != "nt", reason="Windows file cursor")
@pytest.mark.parametrize("fault", [False, True])
def test_buffered_large_list_reuses_cursor_or_discards_result(
    linked_manual, opened, monkeypatch, fault
):
    checks = []
    original = page_source.PageSource.check

    def check(self, *, progress=False):
        if progress:
            checks.append(self)
            if fault and len(checks) == 2:
                raise page_source.SourceError("Cursor error")
        original(self, progress=progress)

    monkeypatch.setattr(page_source.PageSource, "check", check)
    monkeypatch.setattr(mark_review, "monotonic", lambda: 0.0)
    job = Script(linked_manual, LIST, dict(action="marks", index=9999), STOP)
    replies = job.run()[1:]
    (view,) = opened
    assert checks[:2] == [view, view] and view.document.is_closed
    if fault:
        assert replies == [dict(source_failed=True)] and not job.ack.value
    else:
        assert len(checks) == 2 and job.ack.value
        assert replies[0] == dict(data={"rows": [[9999, "Text", "Check platform"]]}, pixels=False)
        assert replies[1]["data"]["marks"][0]["comment"] == "Check platform"
