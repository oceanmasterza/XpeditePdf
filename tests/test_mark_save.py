"""Change bytes in a synthetic working copy after writing, before reopening."""

from contextlib import closing
from pathlib import Path
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader

from core import engine, snapshot, storage


def alter_highlight(data, key, value):
    """Change one dictionary property without editing the appearance stream."""
    with pdf.open(stream=data, filetype="pdf") as staged:
        (mark,) = staged[0].annot_xrefs()
        kind, ref = staged.xref_get_key(mark[0], "AP/N")
        assert kind == "xref"
        appearance = int(ref.split()[0])
        drawing = staged.xref_stream(appearance)
        target = appearance if key.startswith("Resources/") else mark[0]
        if key == "P":
            value = f"{staged.page_xref(1)} 0 R"
        before = staged.xref_get_key(target, key)
        staged.xref_set_key(target, key, value)
        changed = staged.tobytes(no_new_id=True)
    with pdf.open(stream=changed, filetype="pdf") as reopened:
        after = reopened.xref_get_key(target, key)
        assert after != before and after[1] == value
        assert drawing and reopened.xref_stream(appearance) == drawing
    return changed


@pytest.mark.parametrize("mode", ["memory", "large", "path"])
@pytest.mark.parametrize(
    ("find", "replace"),
    [
        (b"(Check units)", b"(Check dates)"),
        (b"/QuadPoints[72 ", b"/QuadPoints[12 "),
        (b".08 .35 .77 RG", b".08 .35 .07 RG"),
        (b"/Underline", b"/StrikeOut"),
        (b"/NM(mark-", b"/NM(copy-"),
        ("P", None),
        ("BM", "/Darken"),
        ("Resources/ExtGState/H/BM", "/Darken"),
        ("CA", "0"),
        ("Resources/ExtGState/H/CA", "0"),
        ("Resources/ExtGState/H/ca", "0"),
    ],
)
def test_incomplete_mark_fails_before_publication(tmp_path, monkeypatch, mode, find, replace):
    src, out = tmp_path / "Document.pdf", tmp_path / "Reviewed.pdf"
    if mode == "path":
        monkeypatch.setattr(storage, "_protected_staging", lambda _: False)
    elif not storage._protected_staging(tmp_path):
        pytest.skip("Requires protected staging")
    if mode == "large":
        monkeypatch.setattr(engine, "_MAPPING_LIMIT", 1)

    highlight = isinstance(find, str)
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 80), "Example field")
        if highlight:
            doc.new_page()
        doc.save(src)
    original = src.read_bytes()
    write = snapshot.write

    def altered(document, target, cancel):
        write(document, target, cancel)
        if isinstance(target, Path):
            data = target.read_bytes()
        else:
            target.seek(0)
            data = target.read()
        if highlight:
            changed = alter_highlight(data, find, replace)
        else:
            assert data.count(find) == 1 and len(find) == len(replace)
            changed = data.replace(find, replace)
        if isinstance(target, Path):
            target.write_bytes(changed)
        else:
            target.seek(0)
            target.write(changed)
            target.truncate()

    with closing(engine.Session(src)) as session:
        first = session.render(0, 1)[0]["words"][0]
        session.edit(
            "highlight" if highlight else "markup",
            0,
            Event(),
            None,
            mark="highlight" if highlight else "underline",
            rects=[first[:4]],
            comment="Check units",
        )
        state = session.state()
        assert state["dirty"]
        (record,) = tmp_path.rglob("*.dpapi")
        checkpoint = record.read_bytes()
        with monkeypatch.context() as hook:
            hook.setattr(snapshot, "write", altered)
            with pytest.raises(ValueError, match="mark verification failed"):
                session.save(out, Event())
        assert not out.exists() and session.state() == state
        assert not list(tmp_path.glob(".pdf-work-*"))
        assert record.read_bytes() == checkpoint
        assert not session.save(out, Event())["dirty"]
    assert src.read_bytes() == original
    with closing(PdfReader(out, strict=True)) as check:
        (ref,) = check.pages[0]["/Annots"]
        assert ref.get_object()["/Contents"] == "Check units"


@pytest.mark.parametrize("large", [True, False])
def test_last_removed_mark_stays_removed_when_pages_move(tmp_path, monkeypatch, large):
    from tests.test_mark_review import add, change, marks
    from tests.test_text_marks import report

    source = tmp_path / "Original.pdf"
    report(source, 90)
    original = source.read_bytes()
    if large:
        if not storage._protected_staging(tmp_path):
            pytest.skip("Requires protected staging")
        monkeypatch.setattr(engine, "_MAPPING_LIMIT", 1)
    stale, output = tmp_path / "Before.pdf", tmp_path / "After.pdf"
    with closing(engine.Session(source)) as session:
        identifier = add(session, 1, "No longer needed")
        change(session, "move", 1, target=0)
        session.save(stale, Event())
        change(session, "remove_mark", 0, identifier=identifier)
        assert marks(session, 0) == []

        def persist_old_revision(_doc, target, _cancel):
            with pdf.open(stale) as old:
                original_write(old, target, _cancel)

        original_write = snapshot.write
        with monkeypatch.context() as hook:
            hook.setattr(snapshot, "write", persist_old_revision)
            with pytest.raises(ValueError, match="mark verification failed"):
                session.save(output, Event())
        assert session.state()["dirty"] and not output.exists()
        # An intentionally reimported page from the original saved copy can
        # carry exactly the same /NM. Its mark must survive, read only.
        change(session, "append", 0, path=str(stale))
        change(session, "move", 2, target=0)
        assert not session.save(output, Event())["dirty"]
    with closing(engine.Session(output)) as saved:
        assert marks(saved, 1) == []
        (old,) = marks(saved, 0)
        assert old["identifier"] is None and old["comment"] == "No longer needed"
    assert source.read_bytes() == original


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("unit", [0.5, 1, 2, 3])
def test_review_position_uses_scaled_display_geometry(tmp_path, rotation, unit):
    from tests.test_text_marks import WORDS, report, selection

    source = tmp_path / "Map.pdf"
    report(source, rotation, unit=unit)
    with closing(engine.Session(source)) as session:
        (word,) = selection(session, rotation, WORDS[:1], unit=unit)
        session.edit("markup", 1, Event(), None, mark="underline", rects=[word])
        (mark,) = session.marks(1, Event())["marks"]
        # The underline appearance box pads each edge by 1/16 of text height.
        padding = 14 * (1.075 + 0.299) * unit / 16
        x, y, r, b = word
        assert mark["rect"] == pytest.approx(
            [x - padding, y - padding, r + padding, b + padding], abs=0.002
        )
