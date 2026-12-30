"""Local annotation titles are untrusted filter data and never part of the export."""

import json
from contextlib import closing
from threading import Event
from unittest.mock import Mock

import pymupdf as pdf
import pytest

from core import comment_export, mark_review
from core.engine import Session
from core.mark_review import AuthorUnavailable, document_marks
from tests.test_page_source import STOP, Script


def listing(session):
    return document_marks(session, Event(), None, include_authors=True)


def test_authors_track_visible_rows_and_read_only_title(tmp_path):
    path = tmp_path / "Local.pdf"
    with pdf.open() as doc:
        doc.set_metadata({"author": "Not a mark"})
        page = doc.new_page()
        note = page.add_text_annot((30, 40), "Same")
        note.set_info(title="Zoë 李 📌", subject="Not a title")
        hidden = page.add_text_annot((30, 80), "Same")
        hidden.set_flags(pdf.PDF_ANNOT_IS_NO_VIEW)
        doc.xref_set_key(hidden.xref, "T", "123")
        outside = page.add_text_annot((900, 900), "Same")
        outside.set_info(title="Out of view")
        reply = page.add_text_annot((32, 140), "Reply")
        reply.set_info(title="Reply author")
        doc.xref_set_key(reply.xref, "IRT", f"{note.xref} 0 R")
        page.add_highlight_annot(pdf.Rect(20, 170, 60, 190))
        page = doc.new_page()
        page.add_ink_annot([[[20, 60], [45, 70]]]).set_info(title="<i>Lee</i>")
        page.add_text_annot((40, 80), "Same")
        doc.save(path)
    original = path.read_bytes()
    rows = [[0, "Text", "Same"], [0, "Highlight", ""], [1, "Ink", ""], [1, "Text", "Same"]]
    with closing(Session(path)) as session:
        assert document_marks(session, Event(), None) == dict(rows=rows)
        assert listing(session) == dict(rows=rows, authors=["Zoë 李 📌", "", "<i>Lee</i>", ""])
    assert path.read_bytes() == original


@pytest.mark.parametrize("encoding", ["utf-16-be", "utf-16-le", "utf-8"])
@pytest.mark.parametrize("marker", ["", "\x1bfr\x1b", "\x1bfrCA\x1b"])
def test_indirect_unicode_author(tmp_path, encoding, marker):
    path = tmp_path / "Unicode.pdf"
    name = "Léa 名 📌"
    encoded = ("\ufeff" + name[0] + marker + name[1:]).encode(encoding)
    with pdf.open() as doc:
        page = doc.new_page()
        note = page.add_text_annot((40, 55), "Hello")
        ref = doc.get_new_xref()
        doc.update_object(ref, f"<{encoded.hex()}>")
        doc.xref_set_key(note.xref, "T", f"{ref} 0 R")
        doc.save(path)
    with closing(Session(path)) as session:
        assert listing(session)["authors"] == [name]


@pytest.mark.parametrize(
    "value",
    [
        "123",
        "/Title",
        "[(Name)]",
        "<610062>",
        "<FEFF004100>",
        "<FEFF004100000042>",
        "<FFFE410000004200>",
        "<FEFFD800>",
        "<FEFF0041DC000041>",
        "<EFBBBFFFFF>",
        "(" + "a" * 513 + ")",
        "(" + "b" * 8192 + ")",
    ],
)
def test_bad_author_is_optional_for_review_but_required_for_filtered_export(tmp_path, value):
    path, target = tmp_path / "Damaged.pdf", tmp_path / "Comments.json"
    with pdf.open() as doc:
        page = doc.new_page()
        page.add_text_annot((35, 42), "First")
        note = page.add_text_annot((35, 92), "Second")
        doc.xref_set_key(note.xref, "T", value)
        doc.save(path)
    with closing(Session(path)) as session:
        with pytest.raises(AuthorUnavailable):
            listing(session)
        rows = document_marks(session, Event(), None)["rows"]
        assert rows == [[0, "Text", "First"], [0, "Text", "Second"]]
        args = dict(revision=0, indices=[0], target=target)
        with pytest.raises(AuthorUnavailable):
            comment_export.save(
                session,
                Event(),
                None,
                **args,
                include_authors=True,
                expected=comment_export.fingerprint(rows, [0], authors=["", ""]),
            )
        assert not target.exists()
        comment_export.save(
            session, Event(), None, **args, expected=comment_export.fingerprint(rows, [0])
        )
        assert json.loads(target.read_bytes()) == {
            "marks": [{"page": 1, "type": "Text", "comment": "First"}]
        }


def test_combined_budget_and_distinct_comment_failures(tmp_path, monkeypatch):
    path = tmp_path / "Budget.pdf"
    name = "📌" * 512
    with pdf.open() as doc:
        doc.new_page().add_text_annot((32, 60), "A").set_info(title=name)
        doc.new_page().add_text_annot((32, 60), "B")
        doc.save(path)
    with closing(Session(path)) as session:
        monkeypatch.setattr(mark_review, "MAX_MARK_CHARS", 514)
        assert listing(session)["authors"] == [name, ""]
        for budget in (513, 512):
            monkeypatch.setattr(mark_review, "MAX_MARK_CHARS", budget)
            with pytest.raises(AuthorUnavailable):
                listing(session)
            assert len(document_marks(session, Event(), None)["rows"]) == 2
        monkeypatch.setattr(mark_review, "MAX_MARK_CHARS", 0)
        with pytest.raises(ValueError) as exc:
            listing(session)
        assert not isinstance(exc.value, AuthorUnavailable)


def test_author_bound_review_export_and_stale_rejection(tmp_path):
    path, target = tmp_path / "Notes.pdf", tmp_path / "Review.json"
    with pdf.open() as doc:
        page = doc.new_page()
        for y, name in enumerate(("Hélène", "Private", "Hélène")):
            page.add_text_annot((32, 60 + 50 * y), "Same").set_info(title=name)
        doc.save(path)
    with closing(Session(path)) as session:
        data = listing(session)
        indices = [0, 2]
        expected = comment_export.fingerprint(data["rows"], indices, authors=data["authors"])
        assert expected != comment_export.fingerprint(data["rows"], indices)
        args = dict(revision=0, indices=indices, target=target, expected=expected)
        for mode in (False, 1, "yes"):
            with pytest.raises(ValueError):
                comment_export.save(session, Event(), None, **args, include_authors=mode)
            assert not target.exists()
        page = session.doc[0]
        page.first_annot.set_info(title="Changed")
        with pytest.raises(ValueError, match="changed"):
            comment_export.save(session, Event(), None, **args, include_authors=True)
        assert not target.exists()
        page.first_annot.set_info(title="Hélène")
        page.first_annot.next.set_info(title="Different unselected author")
        assert comment_export.save(session, Event(), None, **args, include_authors=True) == {
            "rows": 2
        }
    assert json.loads(target.read_bytes()) == {
        "marks": [{"page": 1, "type": "Text", "comment": "Same"}] * 2
    }


def test_author_mode_requires_a_boolean(session):
    with pytest.raises(ValueError) as exc:
        document_marks(session, Event(), None, include_authors=1)
    assert not isinstance(exc.value, AuthorUnavailable)
    assert listing(session) == {"rows": [], "authors": []}


@pytest.mark.parametrize(
    "error",
    [
        pdf.mupdf.FzErrorSyntax,
        pdf.mupdf.FzErrorFormat,
        pdf.mupdf.FzErrorArgument,
        TypeError,
        ValueError,
        RuntimeError,
        MemoryError,
        InterruptedError,
        pdf.mupdf.FzErrorAbort,
        pdf.mupdf.FzErrorSystem,
    ],
)
def test_author_lookup_failure_is_local_except_for_resource_or_cancellation_errors(error):
    note = Mock()
    lookup = note.pdf_annot_obj.return_value.pdf_dict_gets
    lookup.side_effect = error("private data")
    fatal = (MemoryError, InterruptedError, pdf.mupdf.FzErrorAbort, pdf.mupdf.FzErrorSystem)
    with pytest.raises(error if error in fatal else AuthorUnavailable) as exc:
        mark_review._author(note, 512)
    lookup.assert_called_once_with("T")
    if error not in fatal:
        assert "private data" not in str(exc.value)


def test_worker_fallback_only_for_initial_list(tmp_path):
    path, target = tmp_path / "Bad author.pdf", tmp_path / "Review.json"
    with pdf.open() as doc:
        page = doc.new_page()
        page.add_text_annot((40, 45), "First").set_info(title="Author")
        note = page.add_text_annot((40, 90), "Second")
        doc.xref_set_key(note.xref, "T", "<FEFF004100>")
        doc.save(path)
    rows = [[0, "Text", "First"], [0, "Text", "Second"]]
    review = dict(action="document_marks", include_authors=True)
    export = dict(
        action="comment_export",
        include_authors=True,
        revision=0,
        target=str(target),
        indices=[0],
        expected=comment_export.fingerprint(rows, [0], authors=["Author", ""]),
    )
    _, listed, rejected = Script(path, review, export, STOP).run()
    assert listed["data"] == {"rows": rows, "authors_unavailable": True}
    assert "author" in rejected["error"] and not target.exists()
