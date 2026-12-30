"""Review visible margins and independent page geometry on generated PDFs only."""

from contextlib import closing, contextmanager
from io import BytesIO
from pathlib import Path
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core import engine, page_crop, recovery, snapshot, stage, storage
from core.engine import Session
from tests.test_highlight_user_unit import display

MARGINS = [100, 150, 200, 50]


def edit(session, kind="crop_page", index=0, **options):
    if kind == "crop_page":
        options.setdefault("margins", MARGINS[:])
    return session.edit(kind, index, Event(), lambda *_: None, **options)


def ref(doc, contents):
    number = doc.get_new_xref()
    doc.update_object(number, contents)
    return f"{number} 0 R"


def create(path, origin=(0, 0), angle=0, unit=1, mode="media", *, incoming=None):
    x, y = origin
    media = f"[{x} {y} {x + 400} {y + 300}]"
    box = "[50 40 350 240]"
    with pdf.open() as doc:
        doc.new_page(width=400, height=300)
        doc.new_page(width=400, height=300)
        doc[1].insert_text((130, 134), "Other sheet")
        page = doc[0]
        page.insert_text((170, 140), "HELLO", fontsize=14)
        page.insert_text((4, 9) if mode == "media" else (54, 69), "SECRET", fontsize=6)
        page.draw_rect((131, 106, 146, 122), fill=(1, 0, 0), color=None)
        page.draw_rect((225, 168, 245, 190), fill=(0, 0, 1), color=None)
        mark = page.add_rect_annot((154, 155, 168, 170))
        mark.set_colors(stroke=(0, 1, 0), fill=(0, 1, 0))
        mark.update()
        a, b = doc.page_xref(0), doc.page_xref(1)
        parent = int(doc.xref_get_key(a, "Parent")[1].split()[0])
        if mode == "shared":
            box = ref(doc, box)
        for n in (a, b):
            if mode == "inherited":
                node = pdf.mupdf.pdf_lookup_page_obj(pdf._as_pdf_document(doc), int(n == b))
                for key in ("Rotate", "MediaBox"):
                    pdf.mupdf.pdf_dict_dels(node, key)
            dest = parent if mode == "inherited" else n
            doc.xref_set_key(dest, "MediaBox", media)
            doc.xref_set_key(dest, "Rotate", str(angle))
            if mode != "media":
                doc.xref_set_key(dest, "CropBox", box)
            if unit != 1:
                doc.xref_set_key(n, "UserUnit", str(unit))
        for key in ("TrimBox", "ArtBox", "BleedBox"):
            doc.xref_set_key(a, key, "[72 54 308 225]")
        link = "<< /Type /Annot /Subtype /Link /Border [0 0 0] /Rect [172 154 213 172] "
        first = ref(doc, link + f"/Dest [{b} 0 R /Fit] >>")
        action = incoming or f"/A << /S /GoTo /D [{a} 0 R /XYZ 180 160 null] >>"
        second = ref(doc, link + action.replace("TARGET", f"{a} 0 R") + " >>")
        doc.xref_set_key(a, "Annots", f"[{mark.xref} 0 R {first}]")
        doc.xref_set_key(b, "Annots", f"[{second}]")
        doc.save(path, garbage=1, deflate=True)
    return path


def visual(path, i):
    with (
        closing(pdfium.PdfDocument(path)) as doc,
        closing(doc[i]) as page,
        closing(page.render(draw_annots=True)) as raster,
    ):
        return raster.to_pil().convert("RGB")


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize(
    "mode,origin,unit",
    [
        ("media", (0, 0), 1),
        ("local", (35, 20), 2),
        ("inherited", (-15, -30), 1.25),
        ("shared", (0, 0), 0.5),
    ],
)
def test_only_cropped_page_changes(tmp_path, mode, origin, angle, unit):
    src = create(tmp_path / "Plan.pdf", origin, angle, unit, mode)
    out = tmp_path / "Visible.pdf"
    before = src.read_bytes()
    original = visual(src, 0)
    w, h = original.size
    keep = (w // 10, h * 15 // 100, w * 8 // 10, h * 95 // 100)
    with closing(Session(src)) as session:
        assert edit(session)["dirty"]
        shown = session.doc[0].rect
        assert (shown.width, shown.height) == (
            unit * (keep[2] - keep[0]),
            unit * (keep[3] - keep[1]),
        )
        assert session.find(0, "SECRET", 1, Event(), lambda *_: None, all_pages=True)["pages"] == []
        printed, _ = session.render(0, 2, printing=True, native=True)
        assert printed["size"] == [shown.width, shown.height]
        assert (printed["width"], printed["height"]) == (shown.width * 2, shown.height * 2)
        session.save(out, Event())
    assert src.read_bytes() == before
    with closing(PdfReader(src, strict=True)) as old, closing(PdfReader(out, strict=True)) as new:
        left, right = old.pages[0], new.pages[0]
        assert display(right.cropbox, left.cropbox, angle) == list(keep)
        assert old.pages[1].cropbox == new.pages[1].cropbox == left.cropbox
        assert right.rotation == angle and right.get("/UserUnit", 1) == unit
        assert "SECRET" in right.extract_text() and "HELLO" in right.extract_text()
        for key in ("/MediaBox", "/BleedBox", "/TrimBox", "/ArtBox"):
            assert left[key] == right[key]
        for a, b in zip(old.pages, new.pages, strict=True):
            for original_ref, saved_ref in zip(a["/Annots"], b["/Annots"], strict=True):
                old_item, new_item = original_ref.get_object(), saved_ref.get_object()
                assert old_item["/Rect"] == new_item["/Rect"]
        dest = new.pages[1]["/Annots"][0].get_object()["/A"]["/D"]
        assert dest[0] == right.indirect_reference and dest[1:4] == ["/XYZ", 180, 160]
    with pdf.open(src) as old, pdf.open(out) as new:
        for n in range(1, old.xref_length()):
            if n != old.page_xref(0):
                assert old.xref_object(n) == new.xref_object(n)
            assert old.xref_stream_raw(n) == new.xref_stream_raw(n)
    assert visual(out, 0).tobytes() == original.crop(keep).tobytes()
    assert visual(src, 1).tobytes() == visual(out, 1).tobytes()


@pytest.mark.parametrize(
    "bad",
    [
        {},
        dict(kind="crop_image"),
        dict(page=True),
        dict(page=-1),
        dict(page=0.1),
        dict(unexpected="text"),
        dict(margins=None),
        dict(margins=(1, 0, 0, 0)),
        dict(margins=[23, 5]),
        dict(margins=[True, 0, 0, 0]),
        dict(margins=[20, 1.0, 0, 0]),
        dict(margins=[30, 0, -5, 0]),
        dict(margins=[0, 0, 0, 0]),
        dict(margins=[999, 0, 1, 0]),
        dict(margins=[0, 100, 0, 901]),
    ],
)
def test_strict_history_shape(bad):
    op = dict(kind="crop_page", page=0, margins=MARGINS)
    altered = op | bad if bad else dict(kind="crop_page", page=0)
    with pytest.raises(ValueError):
        page_crop.validate(altered)
    for decode in (True, False):
        with pytest.raises(ValueError):
            recovery._ops([altered], decode=decode)


@pytest.mark.parametrize(
    "destination",
    [
        "/Dest [TARGET /XYZ 5 285 0]",
        "/A << /S /GoTo /D [TARGET /XYZ 190 4 0] >>",
        "/Dest /ByName",
        "/Dest [TARGET /XYZ null 162 0]",
        "/Dest [TARGET /FitH 288]",
        "/A << /S /GoTo /D [TARGET /Fit] /Next << /S /GoTo /D [TARGET /Fit] >> >>",
    ],
)
def test_incoming_link_may_land_off_page_even_with_unchanged_destination(tmp_path, destination):
    src = create(tmp_path / "Linked.pdf", incoming=destination)
    with closing(Session(src)) as session:
        prior = session.state()
        with pytest.raises(ValueError):
            edit(session)
        assert session.state() == prior and not session.journal.scan()


def test_optional_layers_and_visible_uri_preserved(tmp_path):
    src, output = tmp_path / "Layers.pdf", tmp_path / "Same layers.pdf"
    with pdf.open() as doc:
        hidden = doc.add_ocg("Construction", on=False)
        page = doc.new_page(width=400, height=300)
        page.insert_text((100, 150), "Present")
        page.insert_text((100, 170), "Still hidden", oc=hidden)
        page.insert_link(
            dict(
                kind=pdf.LINK_URI,
                uri="https://example.invalid/",
                **{"from": pdf.Rect(94, 130, 166, 154)},
            )
        )
        doc.save(src)
    with closing(Session(src)) as session:
        edit(session)
        session.save(output, Event())
    with pdf.open(src) as before, pdf.open(output) as after:
        assert before.get_ocgs() == after.get_ocgs()
        assert after[0].get_text().strip() == "Present"
        [link] = after[0].get_links()
        assert link["uri"] == "https://example.invalid/"
        assert list(link["from"]) == [54, 85, 126, 109]
        with closing(PdfReader(output, strict=True)) as independent:
            op = dict(kind="crop_page", page=0, margins=MARGINS)
            page_crop.verify(after, independent.pages, [op], Event())


@pytest.mark.parametrize("unit,margin", [(1, 880), (0.5, 760), (2, 940)])
def test_minimum_physical_size(tmp_path, unit, margin):
    src = tmp_path / "Units.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=100, height=100)
        doc.xref_set_key(page.xref, "UserUnit", str(unit))
        doc.save(src)
    with closing(Session(src)) as session:
        with pytest.raises(ValueError, match="12"):
            edit(session, margins=[0, 0, 0, margin + 1])
        edit(session, margins=[0, 0, 0, margin])
        assert session.doc[0].rect.height == 12
        session.journal.clear()


def test_marks_repeated_crop_rotate_undo_and_recovery(tmp_path):
    src = create(tmp_path / "Mixed.pdf", (-15, -30), 270, 1.25, "inherited")
    original = src.read_bytes()

    def word():
        return next(w[:4] for w in session.render(0, 1)[0]["words"] if w[4] == "HELLO")

    def pixels():
        return session.doc[0].get_pixmap().digest

    with closing(Session(src)) as session:
        edit(session, "highlight", mark="highlight", rects=[word()], comment="Pier")
        first = pixels()
        values = MARGINS[:]
        edit(session, margins=values)
        values[0] = 555
        cropped = pixels()
        edit(session, "undo")
        assert pixels() == first
        edit(session, "redo")
        assert pixels() == cropped
        edit(session, "rotate", angle=90)
        edit(session, margins=[10, 20, 30, 40])
        edit(session, "markup", mark="underline", rects=[word()])
        final = pixels()
    with closing(Session(src)) as session:
        [entry] = session.journal.scan()
        session.recover(entry["id"], Event())
        assert pixels() == final and len(session.marks(0, Event())["marks"]) == 2
        session.save(tmp_path / "Reviewed.pdf", Event())
        assert not session.journal.scan()
    with pdf.open(tmp_path / "Reviewed.pdf") as saved:
        assert saved[0].get_pixmap().digest == final
    assert src.read_bytes() == original


@pytest.mark.parametrize(
    "case",
    [
        "action",
        "named",
        "outline",
        "clipped",
        "quadrilaterals",
        "rotating",
        "malformed",
        "invalid box",
        "null",
        "unit",
        "null unit",
        "angle",
    ],
)
def test_decline_ambiguous_geometry_and_navigation_before_edit(tmp_path, case):
    source = create(tmp_path / "Start.pdf")
    path = tmp_path / "Ambiguous.pdf"
    with pdf.open(source) as doc:
        page = doc[0]
        note = next(page.annots()).xref
        if case == "action":
            doc.xref_set_key(doc.page_xref(1), "AA", "<<>>")
        elif case == "named":
            doc.xref_set_key(doc.pdf_catalog(), "Names", "<< /Dests << >> >>")
        elif case == "outline":
            doc.set_toc([[1, "Start", 1]])
        elif case == "clipped":
            doc.xref_set_key(note, "Rect", "[37 30 70 42]")
        elif case == "quadrilaterals":
            doc.xref_set_key(note, "QuadPoints", "[5 290 198 290 5 280 198 280]")
        elif case == "rotating":
            page.set_rotation(90)
            doc.xref_set_key(note, "F", str(pdf.PDF_ANNOT_IS_NO_ROTATE))
        elif case == "malformed":
            doc.xref_set_key(note, "Rect", "[10 20 /Right 42]")
        elif case == "invalid box":
            doc.xref_set_key(page.xref, "CropBox", "[-5 1 290 200]")
        elif case == "null":
            doc.xref_set_key(page.xref, "CropBox", "null")
        elif case == "angle":
            doc.xref_set_key(page.xref, "Rotate", "93")
        else:
            doc.xref_set_key(page.xref, "UserUnit", "-1" if case == "unit" else "null")
        doc.save(path)
    with closing(Session(path)) as session:
        state = session.state()
        with pytest.raises(ValueError):
            edit(session)
        assert state == session.state()


def test_session_ocr_boxes_follow_move_and_duplicate_and_protect_both(tmp_path, monkeypatch):
    from core.ocr import overlay

    src = tmp_path / "Scan.pdf"
    with pdf.open() as doc:
        doc.new_page(width=400, height=300)
        doc.new_page(width=400, height=300)
        doc.save(src)
    words = [dict(text="Central", rect=[140, 116, 215, 132], line=[1], confidence=97)]
    monkeypatch.setattr(overlay, "prepare", lambda *a, **k: words)
    with closing(Session(src)) as session:
        edit(session, "ocr", language="eng")
        edit(session, "move", target=1)
        edit(session, "duplicate", 1)
        edit(session)
        before = session.state()
        for index in (1, 2):
            with pytest.raises(ValueError, match="Crop before running OCR"):
                edit(session, index=index)
            assert session.state() == before
        edit(session, "ocr", language="eng")
        assert session.ocr_words(0)["words"][0]["rect"] == words[0]["rect"]
        session.save(tmp_path / "Cropped before OCR.pdf", Event())


def test_cancel_during_preflight_and_verify(session):
    class Stop:
        calls = 0

        def is_set(self):
            self.calls += 1
            return self.calls >= 2

    op = dict(kind="crop_page", page=0, margins=MARGINS[:])
    with pytest.raises(InterruptedError):
        page_crop.apply(session.doc, op, Stop())
    assert not session.doc.is_dirty
    edit(session)
    with pytest.raises(InterruptedError):
        page_crop.verify(session.doc, session.doc, session.past, Stop())
    session.journal.clear()


@pytest.mark.parametrize(
    "mutation",
    [
        "crop",
        "media",
        "trim",
        "unit",
        "note",
        "incoming",
        "omit",
        "swap",
        "order",
        "blank",
        "same length",
        "filter",
        "decode",
    ],
)
@pytest.mark.parametrize("large", [False, True])
def test_damaged_staged_output_keeps_checkpoint_and_original(
    tmp_path, monkeypatch, large, mutation
):
    path = create(tmp_path / "Report.pdf", unit=1.25)
    original = path.read_bytes()
    output = tmp_path / "Candidate.pdf"
    if large:
        if not storage._protected_staging(tmp_path):
            pytest.skip("Requires protected staging")
        monkeypatch.setattr(engine, "_MAPPING_LIMIT", 1)
    write = snapshot.write

    def damage(doc, target, cancel):
        write(doc, target, cancel)
        if isinstance(target, Path):
            raw = target.read_bytes()
        else:
            target.seek(0)
            raw = target.read()
        with pdf.open(stream=raw) as staged:
            front = staged[0]
            if mutation == "omit":
                staged.xref_set_key(front.xref, "Contents", "null")
            elif mutation == "swap":
                contents = staged.xref_get_key(staged[1].xref, "Contents")[1]
                staged.xref_set_key(front.xref, "Contents", contents)
            elif mutation == "order":
                ids = front.get_contents()
                assert len(ids) > 1
                value = "[" + " ".join(f"{n} 0 R" for n in reversed(ids)) + "]"
                staged.xref_set_key(front.xref, "Contents", value)
            elif mutation == "blank":
                staged.update_stream(front.get_contents()[0], b" ")
            elif mutation == "filter":
                staged.xref_set_key(front.get_contents()[0], "Filter", "/ASCIIHexDecode")
            elif mutation == "decode":
                staged.xref_set_key(front.get_contents()[0], "DecodeParms", "<< /Predictor 12 >>")
            elif mutation == "same length":
                item = front.get_contents()[0]
                encoded = staged.xref_stream_raw(item)
                before = staged.xref_get_key(item, "Filter")[1]
                staged.update_stream(item, b" " * len(encoded), compress=False)
                staged.xref_set_key(item, "Filter", before)
                assert len(staged.xref_stream_raw(item)) == len(encoded)
            elif mutation == "incoming":
                [link] = staged[1].annot_xrefs()
                staged.xref_set_key(link[0], "A/D", f"[{front.xref} 0 R /XYZ 100 151 null]")
            elif mutation == "note":
                staged.xref_set_key(next(front.annots()).xref, "Rect", "[190 138 194 142]")
            else:
                key, value = {
                    "crop": ("CropBox", "[41 15 321 255]"),
                    "media": ("MediaBox", "[0 0 401 301]"),
                    "trim": ("TrimBox", "[72 55 308 225]"),
                    "unit": ("UserUnit", "1.5"),
                }[mutation]
                staged.xref_set_key(front.xref, key, value)
            changed = staged.tobytes(no_new_id=True)
        if isinstance(target, Path):
            target.write_bytes(changed)
        else:
            target.seek(0)
            target.write(changed)
            target.truncate()

    with closing(Session(path)) as session:
        edit(session)
        [record] = tmp_path.rglob("*.dpapi")
        before = record.read_bytes()
        with monkeypatch.context() as patch:
            patch.setattr(snapshot, "write", damage)
            with pytest.raises(ValueError, match="crop verification failed"):
                session.save(output, Event())
        assert not output.exists() and record.read_bytes() == before
        assert not list(tmp_path.glob(".pdf-work-*"))
        session.save(output, Event())
    assert path.read_bytes() == original


def test_crop_follows_reorder_duplicate_and_delete(session, tmp_path):
    edit(session, index=1)
    visible = session.doc[1].rect
    edit(session, "duplicate", 1)
    edit(session, "move", 1, target=3)
    edit(session, "delete", 0)
    assert session.doc[0].rect == session.doc[2].rect == visible
    with pdf.open(stream=session.doc.tobytes()) as altered:
        for index in [0, 2]:
            saved = altered[index].cropbox
            altered[index].set_cropbox(altered[index].mediabox)
            with pytest.raises(ValueError, match="crop verification failed"):
                page_crop.verify(session.doc, altered, session.past, Event())
            altered[index].set_cropbox(saved)
    session.save(tmp_path / "Ordered.pdf", Event())


@pytest.mark.parametrize("large", [False, True])
def test_stream_layouts_and_post_crop_text_change(tmp_path, monkeypatch, large):
    src, dst = tmp_path / "Mixed.pdf", tmp_path / "Updated.pdf"
    with pdf.open() as doc:
        for variant in ("bare", "one", "array", "indirect"):
            page = doc.new_page(width=400, height=300)
            if variant == "bare":
                continue
            page.insert_text((105, 135), "SUMMER", fontsize=14)
            if variant == "one":
                page.set_contents(page.get_contents()[0])
            if variant == "indirect":
                value = ref(doc, doc.xref_get_key(page.xref, "Contents")[1])
                doc.xref_set_key(page.xref, "Contents", value)
        doc.save(src, deflate=True)
    reopens = []
    if large:
        if not storage._protected_staging(tmp_path):
            pytest.skip("Requires protected staging")
        monkeypatch.setattr(engine, "_MAPPING_LIMIT", 1)
        reopen = stage.reopen

        @contextmanager
        def count(file):
            reopens.append(file.fileno())
            with reopen(file) as reader:
                yield reader

        monkeypatch.setattr(stage, "reopen", count)
    with closing(Session(src)) as session:
        for i in range(4):
            edit(session, index=i)
        word = session.render(2, 1)[0]["words"][0]
        edit(session, "replace", 2, rects=[word[:4]], value="JUNE")
        session.save(dst, Event())
        with closing(PdfReader(BytesIO(dst.read_bytes()), strict=True)) as check:
            page_crop.verify(session.doc, check.pages, session.past, Event())
    assert len(reopens) == int(large)
    with closing(PdfReader(dst, strict=True)) as reader:
        assert [p.extract_text().strip() for p in reader.pages] == ["", "SUMMER", "JUNE", "SUMMER"]


def test_bound_encoded_stream_reads_and_stop_between_blocks(tmp_path, monkeypatch):
    src = tmp_path / "Program.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        program = doc.get_new_xref()
        doc.update_object(program, "<<>>")
        doc.update_stream(program, b"q Q\n" * 160_000, compress=False)
        page.set_contents(program)
        doc.save(src)
    with closing(Session(src)) as session:
        edit(session)
        data = session.doc.tobytes()
        cancel = Event()
        original = pdf.mupdf.FzStream.fz_read
        chunks = []

        def limited(self, buffer, n):
            assert n <= 256 * 1024
            chunks.append(n)
            if len(chunks) == 2:
                cancel.set()
            return original(self, buffer, n)

        with pdf.open(stream=data) as probe:
            monkeypatch.setattr(pdf.mupdf.FzStream, "fz_read", limited)
            with pytest.raises(InterruptedError):
                page_crop.verify(session.doc, probe, session.past, cancel)
            assert len(chunks) == 2
        session.journal.clear()


def test_large_probe_cannot_fall_back_to_unverified_or_reopened_path(
    tmp_path, monkeypatch, session
):
    if not storage._protected_staging(tmp_path):
        pytest.skip("Requires protected staging")
    monkeypatch.setattr(engine, "_MAPPING_LIMIT", 1)

    def missing():
        raise RuntimeError("No staged reader")

    monkeypatch.setattr(stage, "_library", missing)
    edit(session)
    dest = tmp_path / "Failed.pdf"
    with pytest.raises(RuntimeError, match="No staged reader"):
        session.save(dest, Event())
    assert not dest.exists() and session.state()["dirty"]
    assert not list(tmp_path.glob(".pdf-work-*"))
    session.journal.clear()
