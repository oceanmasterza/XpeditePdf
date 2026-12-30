"""Do not silently change page visibility or lose document and annotation properties."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core.engine import Session
from tests.test_split import _pixels


def edit(session, operation, **opts):
    return session.edit(operation, 0, Event(), lambda *_: None, **opts)


def additional(path, feature):
    with pdf.open() as doc:
        doc.new_page(width=400, height=350).insert_text((50, 60), "Initial page")
        page = doc.new_page(width=400, height=350)
        page.insert_text((48, 67), "Extra page")
        if feature == "layer":
            ref = doc.add_ocg("Hidden", on=False)
            page.draw_rect((70, 70, 160, 160), color=None, fill=(1, 0, 0), oc=ref)
            page.insert_text((45, 210), "HIDDEN", oc=ref)
        elif feature == "comment":
            page.add_text_annot((55, 110), "A comment")
        elif feature == "uri":
            page.insert_link(
                {
                    "kind": pdf.LINK_URI,
                    "uri": "https://example.org/",
                    "from": pdf.Rect(40, 50, 90, 75),
                }
            )
        elif feature == "link":
            page.insert_link(
                dict(
                    kind=pdf.LINK_GOTO,
                    to=pdf.Point(0, 0),
                    page=0,
                    **{"from": pdf.Rect(40, 50, 90, 75)},
                )
            )
        elif feature == "unrecognised":
            doc.xref_set_key(page.xref, "Unrecognised", "true")
        elif feature == "profile":
            doc.xref_set_key(doc.pdf_catalog(), "OutputIntents", "[]")
        elif feature == "version":
            doc.xref_set_key(doc.pdf_catalog(), "Version", "/2.0")
        elif feature == "markup":
            page.add_highlight_annot(page.search_for("Extra"))
            page.set_rotation(90)
            page.set_cropbox(pdf.Rect(10, 15, 380, 335))
            page.set_bleedbox(pdf.Rect(20, 20, 370, 330))
            page.set_artbox(pdf.Rect(45, 45, 340, 310))
            doc.xref_set_key(page.xref, "Group", "<</S/Transparency/CS/DeviceRGB>>")
            doc.xref_set_key(page.xref, "UserUnit", "1.25")
            doc.xref_set_key(page.xref, "Tabs", "/S")
        else:
            raise AssertionError(feature)
        doc.set_metadata({"title": "Do not overwrite the first title"})
        doc.save(path)


@pytest.mark.parametrize(
    ("feature", "reason"),
    [
        ("layer", "layer"),
        ("comment", "annotation"),
        ("uri", "link"),
        ("unrecognised", "properties"),
        ("profile", "profile"),
        ("version", "1.7"),
    ],
)
def test_reject_unsupported_append_and_retain_checkpoint(
    session, source, tmp_path, feature, reason
):
    extra = tmp_path / "append.pdf"
    additional(extra, feature)
    originals = (source.read_bytes(), extra.read_bytes())
    edit(session, "rotate", angle=90)
    edit(session, "rotate", angle=90)
    state = edit(session, "undo")
    (path,) = tmp_path.rglob("*.dpapi")
    checkpoint = path.read_bytes()
    if feature == "layer":
        with pdfium.PdfDocument(extra) as doc:
            assert doc[1].render().to_pil().convert("RGB").getpixel((100, 100)) == (255, 255, 255)
    with pytest.raises(ValueError, match=reason):
        edit(session, "append", path=str(extra))
    assert session.state() == state and session.doc[0].rotation == 90
    assert path.read_bytes() == checkpoint
    edit(session, "redo")
    result = tmp_path / "clean.pdf"
    session.save(result, Event())
    reader = PdfReader(result, strict=True)
    assert len(reader.pages) == 3 and reader.pages[0].rotation == 180
    assert (source.read_bytes(), extra.read_bytes()) == originals


def test_append_preserves_both_appearances_markup_and_first_metadata(session, source, tmp_path):
    extra = tmp_path / "append.pdf"
    additional(extra, "markup")
    originals = (source.read_bytes(), extra.read_bytes())
    assert edit(session, "append", path=str(extra))["count"] == 5
    assert edit(session, "undo")["count"] == 3
    assert edit(session, "redo")["count"] == 5
    result = tmp_path / "combined.pdf"
    session.save(result, Event())
    base, addition, merged = (PdfReader(path, strict=True) for path in (source, extra, result))
    assert merged.metadata == base.metadata
    assert merged.root_object["/PageMode"] == base.root_object["/PageMode"]
    assert len(merged.pages) == 5
    assert merged.root_object.get("/Version", merged.pdf_header[5:]) in ("/1.7", "1.7")
    actual, expected = merged.pages[-1], addition.pages[-1]
    for key in (
        "/Group",
        "/UserUnit",
        "/Tabs",
        "/MediaBox",
        "/ArtBox",
        "/CropBox",
        "/BleedBox",
        "/Rotate",
    ):
        assert actual[key] == expected[key]
    mark = actual["/Annots"][0].get_object()
    assert mark.raw_get("/P") == actual.indirect_reference
    assert mark["/QuadPoints"] == expected["/Annots"][0].get_object()["/QuadPoints"]
    with pdfium.PdfDocument(result) as saved:
        for offset, path, ref in ((0, source, base), (3, extra, addition)):
            with pdfium.PdfDocument(path) as before:
                for i, page in enumerate(ref.pages):
                    assert page.extract_text() == merged.pages[offset + i].extract_text()
                    assert _pixels(saved, offset + i) == _pixels(before, i)
    assert (source.read_bytes(), extra.read_bytes()) == originals


def test_duplicate_must_not_silently_drop_attached_comment(tmp_path):
    extra = tmp_path / "comment.pdf"
    additional(extra, "comment")
    before = extra.read_bytes()
    with closing(Session(extra)) as session:
        state = session.state()
        with pytest.raises(ValueError, match="annotation"):
            session.edit("duplicate", 1, Event(), print)
        assert state == session.state()
    assert extra.read_bytes() == before


def branches(path):
    """Two real page-tree branches with different inherited defaults."""
    with pdf.open() as doc:
        for n in (1, 2, 3, 4):
            page = doc.new_page(width=400, height=350)
            page.insert_text((60, 60), f"Page {n}", fontname="cour" if n < 3 else "helv")
            page.insert_text((40, 280), f"Outside crop {n}")
        root = int(doc.xref_get_key(doc.pdf_catalog(), "Pages")[1].split()[0])
        leaves = [doc.page_xref(i) for i in range(4)]
        nodes = []
        for side in range(2):
            n = doc.get_new_xref()
            nodes.append(n)
            pair = leaves[side * 2 : side * 2 + 2]
            attrs = "/CropBox [15 140 380 335] /Rotate 90" if side == 0 else ""
            # Distinct inherited fonts, page dimensions and a cropped first branch.
            resources = doc.xref_get_key(pair[0], "Resources")[1]
            doc.update_object(
                n,
                f"<</Type/Pages/Count 2/Parent {root} 0 R/Kids[{pair[0]} 0 R {pair[1]} 0 R]/MediaBox[0 0 400 350]/Resources {resources} {attrs}>>",
            )
            for ref in pair:
                contents = doc.xref_get_key(ref, "Contents")[1]
                doc.update_object(ref, f"<</Type/Page/Parent {n} 0 R/Contents {contents}>>")
        doc.update_object(root, f"<</Type/Pages/Count 4/Kids[{nodes[0]} 0 R {nodes[1]} 0 R]>>")
        doc.save(path)


@pytest.mark.parametrize(
    ("kind", "start", "target", "order"),
    [
        ("move", 1, 3, [0, 2, 3, 1]),
        ("move", 3, 0, [3, 0, 1, 2]),
        ("duplicate", 1, 2, [0, 1, 1, 2, 3]),
        ("duplicate", 2, 3, [0, 1, 2, 2, 3]),
        ("append", 0, 0, [0, 1, 2, 3, 0, 1, 2, 3]),
    ],
)
def test_page_tree_changes_preserve_inherited_crop_and_resources(
    tmp_path, kind, start, target, order
):
    source = tmp_path / "branches.pdf"
    branches(source)
    before = source.read_bytes()
    result = tmp_path / "worked.pdf"
    kwargs = (
        {"target": target} if kind == "move" else {"path": str(source)} if kind == "append" else {}
    )
    with closing(Session(source)) as s:
        s.edit(kind, start, Event(), print, **kwargs)
        edit(s, "undo")
        edit(s, "redo")
        s.save(result, Event())
    original, updated = [PdfReader(path, strict=True) for path in (source, result)]
    assert len(updated.pages) == len(order)
    with pdfium.PdfDocument(source) as first, pdfium.PdfDocument(result) as second:
        for i, ref in enumerate(order):
            a, b = original.pages[ref], updated.pages[i]
            assert (a.rotation, tuple(a.cropbox), tuple(a.mediabox)) == (
                b.rotation,
                tuple(b.cropbox),
                tuple(b.mediabox),
            )
            assert a.extract_text() == b.extract_text()
            assert _pixels(first, ref) == _pixels(second, i)
    assert source.read_bytes() == before


def test_cancel_after_one_graft_keeps_last_revision(tmp_path, session, source, monkeypatch):
    from core import page_copy

    cancel = Event()
    original = page_copy._annotations

    def interrupt(*args):
        original(*args)
        cancel.set()

    monkeypatch.setattr(page_copy, "_annotations", interrupt)
    state = edit(session, "rotate", angle=90)
    before = source.read_bytes()
    (snapshot,) = tmp_path.rglob("*.dpapi")
    old = snapshot.read_bytes()
    with pytest.raises(InterruptedError):
        session.edit("append", 0, cancel, print, path=str(source))
    assert snapshot.read_bytes() == old and source.read_bytes() == before
    assert session.state() == state and session.doc[0].rotation == 90


def test_old_checkpoint_cannot_restore_an_unsafe_append(source, tmp_path):
    from core.storage import identity

    extra = tmp_path / "layered.pdf"
    additional(extra, "layer")
    before = source.read_bytes(), extra.read_bytes()
    with closing(Session(source)) as old:
        old.journal.write(
            [dict(kind="append", page=0, path=str(extra), stamp=identity(extra))], cancel=Event()
        )
    (draft,) = tmp_path.rglob("*.dpapi")
    checkpoint = draft.read_bytes()
    with closing(Session(source)) as later:
        (item,) = later.journal.scan()
        state = later.state()
        with pytest.raises(ValueError, match="layer"):
            later.recover(item["id"], Event())
        assert later.journal.scan() == [item]
        assert later.state() == state
    assert before == (source.read_bytes(), extra.read_bytes())
    assert draft.read_bytes() == checkpoint


def test_duplicate_preserves_separate_annotation_parents_and_pixels(tmp_path):
    extra = tmp_path / "original.pdf"
    additional(extra, "markup")
    before = extra.read_bytes()
    result = tmp_path / "copied.pdf"
    with closing(Session(extra)) as session:
        session.edit("duplicate", 1, Event(), print)
        session.save(result, Event())
    reader = PdfReader(result, strict=True)
    first, second = reader.pages[1], reader.pages[2]
    assert first["/Annots"][0] != second["/Annots"][0]
    for page in (first, second):
        mark = page["/Annots"][0].get_object()
        assert mark.raw_get("/P") == page.indirect_reference
    with pdfium.PdfDocument(extra) as before_doc, pdfium.PdfDocument(result) as saved:
        assert _pixels(before_doc, 1) == _pixels(saved, 1) == _pixels(saved, 2)
    assert extra.read_bytes() == before


def ambiguous_path(tmp_path, key, location):
    source = tmp_path / "unsafe.pdf"
    seed = tmp_path / "valid.pdf"
    branches(seed)
    with pdf.open(seed) as doc:
        leaf = doc.page_xref(1)
        parent = int(doc.xref_get_key(leaf, "Parent")[1].split()[0])
        if location == "missing":
            doc.xref_set_key(parent, "MediaBox", "null")
            doc.update_object(parent, doc.xref_object(parent).replace("/MediaBox null", ""))
        else:
            ref = parent if location == "branch" else leaf
            if location == "indirect":
                empty = doc.get_new_xref()
                doc.update_object(empty, "null")
                doc.xref_set_key(ref, key, f"{empty} 0 R")
            else:
                doc.xref_set_key(ref, key, "null")
        doc.save(source)
    return source


@pytest.mark.parametrize("key", ["MediaBox", "CropBox", "Rotate", "Resources"])
@pytest.mark.parametrize("location", ["direct", "indirect", "branch"])
def test_ambiguous_inherited_value_blocks_edit_and_clean_save(tmp_path, key, location):
    path = ambiguous_path(tmp_path, key, location)
    original = path.read_bytes()
    dest = tmp_path / "saved.pdf"
    with closing(Session(path)) as session:
        state = session.state()
        with pytest.raises(ValueError, match="null"):
            session.save(dest, Event())
        with pytest.raises(ValueError, match="null"):
            edit(session, "rotate", angle=90)
        assert session.state() == state
    assert not dest.exists() and not list(tmp_path.rglob("*.dpapi"))
    assert original == path.read_bytes()


@pytest.mark.parametrize("location", ["indirect", "missing"])
def test_import_extract_and_split_reject_ambiguous_page_size(tmp_path, session, location):
    from core.split import split, write_range

    path = ambiguous_path(tmp_path, "CropBox", location)
    dest = tmp_path / "part.pdf"
    directory = tmp_path / "parts"
    original = path.read_bytes()
    state = session.state()
    with pytest.raises(ValueError, match="null|MediaBox"):
        edit(session, "append", path=str(path))
    assert session.state() == state
    with closing(Session(path)) as opened:
        with pytest.raises(ValueError, match="null|MediaBox"):
            write_range(opened, dest, 1, 2, Event(), print)
        with pytest.raises(ValueError, match="null|MediaBox"):
            split(opened, directory, 2, Event(), print)
    assert original == path.read_bytes()
    assert not dest.exists() and not directory.exists()
    assert not list(tmp_path.rglob("*.dpapi"))
