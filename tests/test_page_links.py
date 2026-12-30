"""Internal page links use the current page tree and never expose PDF actions."""

import json
from contextlib import closing
from threading import Event
from unittest.mock import Mock

import pymupdf as pdf
import pytest
from pypdf import PdfReader

from core import page_links
from core.engine import Session
from core.page_source import _Inspection
from tests.test_highlight_user_unit import display
from tests.test_page_crop import create, ref

LOCAL = "/Dest [TARGET /Fit]"


def guide(path, entries, *, rect="[30 20 122 56]", names="tree", **properties):
    """Each entry describes a link on page one. Two later pages can be targets."""
    with pdf.open() as doc:
        for _ in range(3):
            doc.new_page(width=240, height=180)
        page, target, other = (doc.page_xref(i) for i in range(3))
        links = []
        for entry in entries:
            body = entry.replace("TARGET", f"{target} 0 R").replace("OWNER", f"{page} 0 R")
            links.append(ref(doc, f"<</Subtype /Link /Rect {rect} {body}>>"))
        doc.xref_set_key(page, "Annots", ref(doc, "[" + " ".join(links) + "]"))
        for key, value in properties.items():
            doc.xref_set_key(page, key, value)
        catalog = doc.pdf_catalog()
        if names in ("legacy", "both"):
            doc.xref_set_key(catalog, "Dests", f"<</chapter [{target} 0 R /FitH null]>>")
        if names in ("tree", "both"):
            tree = f"<</Dests <</Names [(chapter) <</D [{other} 0 R /FitB]>>]>>>>"
            doc.xref_set_key(catalog, "Names", tree)
        if names == "unicode":
            keys = f"<FEFF0041> [{target} 0 R /Fit] <FEFF0042> [{other} 0 R /Fit]"
            doc.xref_set_key(catalog, "Names", f"<</Dests <</Names [{keys}]>>>>")
        doc.save(path)
    return path


def read(session, index=0):
    data = page_links.read(session, index, Event())
    return json.loads(json.dumps(data, allow_nan=False))


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_inherited_crop_rotation_user_unit_and_nonlink_annotation(tmp_path, angle):
    path = create(tmp_path / "Plan.pdf", (-15, -30), angle, 1.25, "inherited")
    original = path.read_bytes()
    with closing(Session(path)) as session, closing(PdfReader(path, strict=True)) as check:
        for index in (0, 1):
            page = check.pages[index]
            link = page["/Annots"][-1].get_object()
            assert link["/Subtype"] == "/Link"
            coords = display(link["/Rect"], page.cropbox, page.rotation)
            target = link["/Dest"] if index == 0 else link["/A"]["/D"]
            assert target[0] == check.pages[1 - index].indirect_reference
            item = [1.25 * n for n in coords] + [1 - index]
            assert read(session, index) == dict(
                index=index, revision=0, count=2, items=[item], partial=False
            )
        assert not session.doc.is_dirty and not session.past
    assert path.read_bytes() == original


def test_direct_named_and_overlapping_links_on_borrowed_document(tmp_path, monkeypatch):
    entries = [
        LOCAL + " /P OWNER /Type /Annot /F 4 /Contents (Private label)",
        "/Dest (chapter)",
        "/A <</Type /Action /S /GoTo /D (chapter)>>",
        "/A <</S /GoTo /D [TARGET /XYZ null 81 0]>>",
        "/Dest [TARGET /FitR 1 1 22 30]",
    ]
    path = guide(tmp_path / "links.pdf", entries)
    with closing(Session(path)) as session:
        owner = _Inspection(session.doc, 0, "", False, (), session.unchanged)
        monkeypatch.setattr(pdf.Document, "load_page", lambda *_: pytest.fail("Loaded a page"))
        data = read(owner)
        assert data == dict(
            index=0,
            revision=0,
            count=3,
            partial=False,
            items=[[30, 124, 122, 160, to] for to in (1, 2, 2, 1, 1)],
        )
        assert read(owner, 1)["items"] == [] and not read(owner, 1)["partial"]


def test_legacy_named_link_and_conflicting_name_tree(tmp_path):
    with closing(
        Session(guide(tmp_path / "legacy.pdf", ["/Dest /chapter"], names="legacy"))
    ) as session:
        assert read(session)["items"] == [[30, 124, 122, 160, 1]]
    entries = ["/Dest (chapter)", LOCAL]
    with closing(Session(guide(tmp_path / "both.pdf", entries, names="both"))) as session:
        result = read(session)
        assert result["partial"] and result["items"] == [[30, 124, 122, 160, 1]]
        assert "truncated" not in result


@pytest.mark.parametrize(
    "names,first,second",
    [
        ("legacy", "/chapter", "/missing"),
        ("tree", "(chapter)", "(missing)"),
        ("unicode", "<FEFF0041>", "<FEFF0042>"),
    ],
)
def test_name_lookup_once_per_distinct_key_and_request(tmp_path, monkeypatch, names, first, second):
    entries = [
        f"/Dest {first}",
        f"/A <</S /GoTo /D {first}>>",
        f"/Dest {second}",
        f"/Dest {second}",
    ]
    path = guide(tmp_path / "lookup.pdf", entries, names=names)
    expected = {"legacy": [1, 1], "tree": [2, 2], "unicode": [1, 1, 2, 2]}
    with closing(Session(path)) as session:
        lookup = Mock(wraps=pdf.mupdf.pdf_lookup_dest)
        monkeypatch.setattr(pdf.mupdf, "pdf_lookup_dest", lookup)
        for _ in range(2):
            result = read(session)
            assert [item[4] for item in result["items"]] == expected[names]
            assert lookup.call_count == 2
            lookup.reset_mock()


@pytest.mark.parametrize(
    "entry",
    [
        "/A <</S /URI /URI (https://example.invalid/private)>>",
        "/A <</S /GoToR /F (private.pdf) /D [0 /Fit]>>",
        "/A <</S /Launch /F (private)>>",
        "/A <</S /JavaScript /JS (private)>>",
        "/A <</S /GoTo /D [TARGET /Fit] /Next <</S /URI /URI (private)>>>>",
        "/A <</S /GoTo /D [TARGET /Fit] /F (private)>>",
        LOCAL + " /A <</S /GoTo /D (chapter)>>",
        LOCAL + " /AA <</U <</S /JavaScript /JS (private)>>>>",
        LOCAL + " /PA <</S /URI /URI (private)>>",
        LOCAL + " /OC <</Type /OCG /Name (private)>>",
        LOCAL + " /QuadPoints [30 20 50 20 50 50 30 50]",
        LOCAL + " /P TARGET",
        "/Dest [1 /Fit]",
        "/Dest [TARGET /Unknown]",
        "/Dest [TARGET /XYZ]",
        "/Dest [TARGET /XYZ 0 10 (private)]",
        "/Dest [TARGET /FitR 2 3 5 2]",
        "/Dest (private)",
    ],
)
def test_unavailable_link_does_not_hide_next_valid_one(tmp_path, entry):
    with closing(Session(guide(tmp_path / "blocked.pdf", [entry, LOCAL]))) as session:
        data = read(session)
        assert data["partial"] and data["items"] == [[30, 124, 122, 160, 1]]
        assert "truncated" not in data
        assert "private" not in json.dumps(data) and not session.doc.is_dirty


def test_hidden_readonly_dynamic_and_invalid_flags_are_omitted(tmp_path):
    flags = [1, 2, 8, 16, 32, 64, 256, -1, 2**32, 2.3, "(hidden)"]
    entries = [f"{LOCAL} /F {flag}" for flag in flags]
    with closing(Session(guide(tmp_path / "hidden.pdf", entries))) as session:
        result = read(session)
        assert result["partial"] and not result["items"]


@pytest.mark.parametrize(
    "properties",
    [
        {"rect": "[0 0 10]"},
        {"rect": "[0 0 10 null]"},
        {"rect": "[100 10 10 100]"},
        {"rect": "[0 2 1 2]"},
        {"rect": "[300 30 340 70]"},
        {"Annots": "(invalid)"},
        {"Annots": "[12 null]"},
        {"Rotate": "45"},
        {"UserUnit": "-1"},
    ],
)
def test_invalid_or_invisible_regions(tmp_path, properties):
    with closing(Session(guide(tmp_path / "invalid.pdf", [LOCAL], **properties))) as session:
        result = read(session)
        assert result["partial"] and result["items"] == []


def test_crop_clips_only_to_visible_area(tmp_path):
    src = guide(tmp_path / "clipped.pdf", [LOCAL], CropBox="[50 32 225 161]", Rotate="90")
    with closing(Session(src)) as session:
        assert read(session)["items"] == [[0, 0, 24, 72, 1]]


def test_reorder_rotate_and_undo_follow_the_current_revision(tmp_path):
    path = guide(tmp_path / "working.pdf", [LOCAL])
    before = path.read_bytes()
    with closing(Session(path)) as session:
        for kind, index, options, item in (
            ("move", 2, {"target": 1}, [30, 124, 122, 160, 2]),
            ("rotate", 0, {"angle": 90}, [20, 30, 56, 122, 2]),
            ("undo", 0, {}, [30, 124, 122, 160, 2]),
            ("undo", 0, {}, [30, 124, 122, 160, 1]),
        ):
            state = session.edit(kind, index, Event(), lambda *_: None, **options)
            data = read(session)
            assert data["revision"] == state["revision"] and data["items"] == [item]
            assert session.state() == state
    assert path.read_bytes() == before


def test_result_and_scan_limits_cancel_and_source_check(tmp_path, monkeypatch):
    path = guide(tmp_path / "many.pdf", [LOCAL] * 513)
    with closing(Session(path)) as session:
        data = read(session)
        assert len(data["items"]) == 512 and data["partial"] and data["truncated"]
        monkeypatch.setattr(page_links, "MAX_ANNOTS", 4)
        data = read(session)
        assert len(data["items"]) == 4 and data["partial"] and data["truncated"]
        cancel = Mock()
        cancel.is_set.side_effect = [False, False, True]
        with pytest.raises(InterruptedError):
            page_links.read(session, 0, cancel)
        assert not session.doc.is_dirty
        session.stamp = None
        with pytest.raises(RuntimeError, match="source changed"):
            read(session)


def test_exact_limit_and_unsupported_action_do_not_trigger_truncation(tmp_path, monkeypatch):
    monkeypatch.setattr(page_links, "MAX_ITEMS", 2)
    entries = [LOCAL, LOCAL, "/A <</S /URI /URI (private)>>"]
    with closing(Session(guide(tmp_path / "exact.pdf", entries))) as session:
        result = read(session)
        assert len(result["items"]) == 2 and result["partial"] and "truncated" not in result


@pytest.mark.parametrize("index", [-1, True, 1.0, 3])
def test_invalid_page(session, index):
    with pytest.raises(ValueError):
        read(session, index)
