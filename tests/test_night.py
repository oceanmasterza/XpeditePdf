"""Display-only colour masks from synthetic pages and nested image resources."""

from contextlib import closing
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pytest
from PIL import Image, ImageChops, ImageCms
from PySide6.QtGui import QImage, QPainter

from apps.night import recolour
from core import night, paint_colours
from core.engine import Session
from core.ink import check_ink
from core.page_objects import page_textpage, text_trace
from tests.test_word_grid import _objects


def _image(alpha=False):
    raw = BytesIO()
    image = Image.new("RGBA" if alpha else "RGB", (48, 32), "#468cac80" if alpha else "#468cac")
    image.paste("orange", (2, 5, 24, 17))
    image.save(raw, "PNG" if alpha else "JPEG")
    return raw.getvalue()


def _regions(page):
    return night.protected_regions(page, page_textpage(page, flags=pdf.TEXTFLAGS_WORDS))


def _mixed(angle, unit):
    with pdf.open() as doc, pdf.open() as form:
        inner = form.new_page(width=48, height=32)
        inner.insert_image(inner.rect, stream=_image())
        page = doc.new_page(width=480, height=320)
        page.insert_text((45, 70), "Harbour report", fontsize=17)
        page.insert_text((45, 99), "Late", fontsize=13, color=(0.85, 0.05, 0))
        page.show_pdf_page(pdf.Rect(150, 112, 372, 260), form, 0)
        page.draw_rect((384, 48, 426, 75), fill=(0, 0.42, 0.41), color=None)
        page.draw_line((45, 282), (424, 282), color=(0.8, 0.3, 0), width=2)
        page.set_cropbox(pdf.Rect(30, 24, 450, 298))
        doc.xref_set_key(page.xref, "UserUnit", str(unit))
        parent = int(doc.xref_get_key(page.xref, "Parent")[1].split()[0])
        doc.xref_set_key(parent, "Rotate", str(angle))
        node = pdf.mupdf.pdf_lookup_page_obj(pdf._as_pdf_document(doc), 0)
        pdf.mupdf.pdf_dict_dels(node, "Rotate")
        return doc.tobytes()


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("unit", [1, 1.25])
def test_display_coordinates_for_nested_photo_logo_rule_and_coloured_label(angle, unit):
    # Derive the expected geometry directly from the original drawing coordinates.
    def shown(box):
        x, y, r, b = box
        x, y, r, b = x - 30, y - 24, r - 30, b - 24
        w, h = 420, 274
        for _ in range(angle // 90):
            x, y, r, b, w, h = h - b, x, h - y, r, h, w
        return [v * unit for v in (x, y, r, b)]

    with pdf.open(stream=_mixed(angle, unit)) as doc:
        page = doc[0]
        before = _objects(doc)
        raster = page.get_pixmap()
        pixels = raster.samples
        textpage = page_textpage(page, flags=pdf.TEXTFLAGS_WORDS)
        words = textpage.extractWORDS()
        boxes = night.protected_regions(page, textpage)
        assert len(boxes) == 4
        assert shown((150, 112, 372, 260)) in boxes
        assert shown((384, 48, 426, 75)) in boxes
        assert shown((44, 281, 425, 283)) in boxes
        assert any(pdf.Rect(shown((46, 92, 56, 94))) in pdf.Rect(q) for q in boxes)
        assert not any(pdf.Rect(q).intersects(shown((48, 62, 84, 70))) for q in boxes)
        assert _objects(doc) == before
        assert page.get_pixmap().samples == pixels == raster.samples
        assert textpage.extractWORDS() == words


def test_plain_text_and_opaque_annotation():
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((30, 50), "Plain text")
        assert _regions(page) == []
        mark = page.add_rect_annot((130, 120, 225, 135))
        mark.update()
        [area] = _regions(page)
        assert pdf.Rect(130, 120, 225, 135) in pdf.Rect(area)


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("kind", ["fill", "stroke", "black-fill-red-outline", "outside"])
def test_saturated_italic_overhang_keeps_every_chromatic_pixel(angle, kind):
    with pdf.open() as doc:
        page = doc.new_page(width=263.25, height=183.75)
        page.insert_text((26, 53), "Ledger 2", fontsize=17)
        # A j painted past the crop can lean back into the visible page.
        page.insert_text(
            (245 if kind == "outside" else 92, 125),
            "jf",
            fontsize=58,
            fontname="tibi",
            color=(1, 0, 0),
            fill=(0, 0, 0) if kind == "black-fill-red-outline" else (1, 0, 0),
            render_mode={"stroke": 1, "black-fill-red-outline": 2}.get(kind, 0),
        )
        page.set_cropbox(pdf.Rect(12.25, 8.75, 243.5, 174.5))
        page.set_rotation(angle)
        doc.xref_set_key(page.xref, "UserUnit", "1.25")
        raster = page.get_pixmap(matrix=pdf.Matrix(1.75, 1.75))
        original = QImage(
            raster.samples, raster.width, raster.height, raster.stride, QImage.Format.Format_RGB888
        ).convertToFormat(QImage.Format.Format_RGB32)
        display = original.copy()
        data = dict(image=original, size=list(page.rect)[2:], night_regions=_regions(page))
        with QPainter(display) as painter:
            recolour(painter, display.rect(), display.size(), data)
        assert original.pixelColor(2, 2) != display.pixelColor(2, 2)

        def rgb(image):
            return Image.frombytes(
                "RGB",
                image.size().toTuple(),
                image.constBits(),
                "raw",
                "BGRX",
                image.bytesPerLine(),
            )

        before = rgb(original)
        r, g, b = before.split()
        chromatic = ImageChops.lighter(ImageChops.difference(r, g), ImageChops.difference(r, b))
        assert chromatic.getbbox()
        changed = ImageChops.difference(before, rgb(display))
        assert changed.crop(chromatic.getbbox()).getbbox() is None


def test_opt_in_only_preserves_session_pixels_and_selection(tmp_path, monkeypatch):
    def unexpected(*_):
        pytest.fail("Reading colours requested on a standard render")

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "Pier.pdf"
    original = _mixed(90, 1.25)
    path.write_bytes(original)
    with closing(Session(path)) as session:
        with monkeypatch.context() as default:
            default.setattr(night, "protected_regions", unexpected)
            normal, pixels = session.render(0, 1.25, preview=True)
            assert "night_regions" not in normal
            for mode in ("thumbnail", "printing"):
                result, _ = session.render(0, 1, night=True, **{mode: True})
                assert "night_regions" not in result
            print_pixels = session.render(0, 1, printing=True)[1]
        display, same_pixels = session.render(0, 1.25, preview=True, night=True)
        assert len(display.pop("night_regions")) == 4
        assert display == normal and same_pixels == pixels
        assert session.render(0, 1, printing=True)[1] == print_pixels
        assert not session.past and not session.state()["dirty"]
    assert path.read_bytes() == original


@pytest.mark.parametrize("condition", ["empty", "ocr", "wallpaper", "masked", "opacity", "blend"])
def test_unverified_or_image_only_pages_retain_original_colours(condition):
    with pdf.open() as doc:
        page = doc.new_page(width=480, height=320)
        if condition != "empty":
            page.insert_text(
                (30, 45),
                "Amount",
                render_mode=3 if condition == "ocr" else 0,
                fill_opacity=0.5 if condition == "opacity" else 1,
            )
        if condition == "wallpaper":
            page.insert_image(page.rect, stream=_image())
        if condition == "masked":
            page.insert_image((120, 150, 240, 230), stream=_image(alpha=True))
        if condition == "blend":
            mark = page.add_highlight_annot(page.search_for("Amount"))
            mark.update()
        # The stricter display-only rules do not affect the existing preflight.
        assert check_ink(page, Event()) is None
        assert _regions(page) is None


@pytest.mark.parametrize("condition", ["transparency", "no-rotate", "no-zoom", "malformed"])
def test_decline_unverifiable_page_and_annotation_geometry(condition):
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((30, 45), "Survey")
        if condition == "transparency":
            doc.xref_set_key(page.xref, "Group", "<< /S /Transparency /CS /DeviceRGB >>")
        else:
            mark = page.add_rect_annot((90, 60, 110, 80))
            flags = {"no-rotate": "16", "no-zoom": "8", "malformed": "/Flag"}
            doc.xref_set_key(mark.xref, "F", flags[condition])
        assert _regions(page) is None


def _stream(doc, dictionary, commands):
    n = doc.get_new_xref()
    doc.update_object(n, dictionary)
    doc.update_stream(n, commands)
    return f"{n} 0 R"


@pytest.mark.parametrize("pattern", [True, False])
def test_photos_painted_as_repeated_tiles_or_glyphs(pattern):
    with pdf.open() as doc:
        page = doc.new_page(width=480, height=320)
        page.insert_text((30, 44), "Heading")
        ref = page.insert_image(pdf.Rect(600, 90, 780, 210), stream=_image())
        resources = f"<< /XObject << /Photo {ref} 0 R >> >>"
        local = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
        if pattern:
            # A drawing log can show a single tile even when dozens are painted.
            tile = _stream(
                doc,
                "<< /Type /Pattern /PatternType 1 /PaintType 1 /TilingType 1 "
                f"/BBox [0 0 90 60] /XStep 90 /YStep 60 /Resources {resources} >>",
                b"q 90 0 0 60 0 0 cm /Photo Do Q",
            )
            doc.xref_set_key(local, "Pattern", f"<< /Pic {tile} >>")
            commands = b"q /Pattern cs /Pic scn 20 15 430 180 re f Q"
        else:
            glyph = _stream(doc, "<< >>", b"1000 0 d0 q 1000 0 0 600 0 0 cm /Photo Do Q")
            font = doc.get_new_xref()
            doc.update_object(
                font,
                "<< /Type /Font /Subtype /Type3 /Name /Pic /FontBBox [0 0 1000 600] "
                f"/FontMatrix [0.001 0 0 0.001 0 0] /CharProcs << /A {glyph} >> "
                "/Encoding << /Type /Encoding /Differences [65 /A] >> /FirstChar 65 "
                f"/LastChar 65 /Widths [1000] /Resources {resources} >>",
            )
            doc.xref_set_key(local, "Font/Pic", f"{font} 0 R")
            commands = b"q BT /Pic 160 Tf 50 85 Td (A) Tj ET Q"
        doc.update_stream(page.get_contents()[-1], commands)
        assert page.get_pixmap().pixel(120, 175) != (255, 255, 255)
        assert _regions(page) is None


@pytest.mark.parametrize("route", ["inherited", "appearance", "states"])
@pytest.mark.parametrize(
    "resource",
    [
        "/Font << /Symbol << /Subtype /Type#33 >> >>",
        "/Pattern << /Tile << /PatternType 1 >> >>",
        "/ExtGState << /GS << /ca 0.5 >> >>",
        "/ExtGState << /GS << /Font [<< /Subtype /Type3 >> 12] >> >>",
        "/ExtGState << /GS << /SMask << /S /Alpha >> >> >>",
    ],
)
def test_nested_forms_and_annotation_appearances(route, resource):
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((20, 40), "Dock")
        inner = _stream(
            doc,
            f"<< /Subtype /Form /BBox [0 0 20 20] /Resources << {resource} >> >>",
            b"q Q",
        )
        outer = _stream(
            doc,
            f"<< /Subtype /Form /BBox [0 0 20 20] /Resources << /XObject << /B {inner} >> >> >>",
            b"q Q",
        )
        if route == "inherited":
            resources = doc.xref_get_key(page.xref, "Resources")[1]
            doc.xref_set_key(int(resources.split()[0]), "XObject", f"<< /A {outer} >>")
            parent = int(doc.xref_get_key(page.xref, "Parent")[1].split()[0])
            doc.xref_set_key(parent, "Resources", resources)
            node = pdf.mupdf.pdf_lookup_page_obj(pdf._as_pdf_document(doc), 0)
            pdf.mupdf.pdf_dict_dels(node, "Resources")
        else:
            normal = outer if route == "appearance" else f"<< /On {outer} >>"
            mark = page.add_rect_annot((90, 60, 110, 80))
            doc.xref_set_key(mark.xref, "AP", f"<< /N {normal} >>")
        data = doc.tobytes()
    with pdf.open(stream=data) as reopened:
        page = reopened[0]
        assert "Dock" in page.get_text()
        before = _objects(reopened)
        assert _regions(page) is None
        assert _objects(reopened) == before


def test_bounded_clipped_regions_and_safe_fallback(monkeypatch):
    with pdf.open() as doc:
        page = doc.new_page(width=200, height=140)
        page.insert_text((30, 40), "Site")
        for _ in range(2):
            page.insert_image((-30, 60, 45, 95), stream=_image(), keep_proportion=False)
        assert _regions(page) == [[0, 60, 45, 95]]
        paint = night.paint_log(page)
        monkeypatch.setattr(night, "paint_log", lambda _: paint)
        for bad in ("unknown", "fill-path"):
            paint[:] = [(bad, (10, 20, float("nan") if bad == "fill-path" else 20, 30))]
            assert _regions(page) is None
        paint[:] = [("stroke-path", (x, 70, x + 1, 71)) for x in range(97)]
        assert _regions(page) is None
        paint[:] = [("fill-text", (1, 20, 90, 32))] * 4097
        assert _regions(page) is None

        def unsupported(_):
            raise RuntimeError("Unsupported device operation")

        monkeypatch.setattr(night, "paint_log", unsupported)
        assert _regions(page) is None


def test_colour_metadata_mismatch_keeps_original_page(monkeypatch):
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((25, 40), "Red", color=(1, 0, 0))
        page.draw_line((30, 70), (55, 70))
        real = night.paint_log(page)
        assert _regions(page)
        records = []
        monkeypatch.setattr(night, "paint_log", lambda _: records)
        for wrong in (
            [],
            real[:-1],
            real + [real[-1]],
            real[::-1],
            [("stroke-text", real[0][1]), real[1]],
            [real[0], ("fill-path", real[1][1])],
        ):
            records[:] = wrong
            assert _regions(page) is None
        records[:] = real
        monkeypatch.setattr(night, "paint_colours", lambda *_: [(0, (0, 0, 0))])
        assert _regions(page) is None


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_observer_matches_text_trace_for_each_paint_operation(angle):
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((30, 40), "First", color=(0.4,))
        page.draw_rect((20, 60, 50, 80), fill=(1, 0, 0))
        page.insert_text((35, 82), "Invisible", render_mode=3)
        page.insert_image((80, 60, 120, 88), stream=_image())
        page.insert_text((35, 95), "Text", color=(0.8, 0, 0))
        page.insert_text(
            (35, 115), "Outline", color=(0.2, 0.8, 0.9, 0.1), fill=(0.2,), render_mode=2
        )
        note = page.add_freetext_annot((35, 180, 166, 220), "Colour note", text_color=(0, 0.3, 1))
        note.update()
        page.set_rotation(angle)
        doc.xref_set_key(page.xref, "UserUnit", "1.25")
        before = _objects(doc)
        log = night.paint_log(page)
        paints = paint_colours.paint_colours(page, log)
        assert len(paints) == 5
        assert paints == [(r["seqno"], r["color"]) for r in text_trace(page) if r["type"] != 3]
        assert page.rotation == angle
        assert _objects(doc) == before


def test_one_paint_operation_can_cover_multiple_spans():
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_font(fontname="helv")
        page.insert_font(fontname="cour")
        page.insert_text((28, 54), "Placeholder")
        doc.update_stream(
            page.get_contents()[0],
            b"BT 1 0 0 rg 35 790 Td /helv 14 Tf (A) Tj /cour 14 Tf (B) Tj ET",
        )
        runs = text_trace(page)
        assert len(runs) == 2 and runs[0]["seqno"] == runs[1]["seqno"]
        assert night.paint_colours(page, night.paint_log(page)) == [(0, (1, 0, 0))]
        assert _regions(page)


@pytest.mark.parametrize("feature", ["profile", "intent", "overprint", "mode", "path"])
def test_nonstandard_text_ink_keeps_original_colours(feature):
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((30, 50), "Colour", color=(1, 0, 0))
        content = page.get_contents()[0]
        local = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
        if feature == "profile":
            profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
            ref = _stream(doc, "<< /N 3 /Alternate /DeviceRGB >>", profile)
            doc.xref_set_key(local, "ColorSpace", f"<< /Profile [/ICCBased {ref}] >>")
            doc.update_stream(
                content, b"/Profile cs 1 0 0 scn BT /helv 12 Tf 30 750 Td (Marker) Tj ET"
            )
        elif feature == "intent":
            doc.update_stream(content, b"/Perceptual ri\n" + doc.xref_stream(content))
        elif feature == "path":
            doc.xref_set_key(local, "ExtGState", "<< /Mode << /op true >> >>")
            doc.update_stream(content, doc.xref_stream(content) + b"\n/Mode gs 20 20 40 10 re f")
        else:
            key = "/op true" if feature == "overprint" else "/OPM 1"
            doc.xref_set_key(local, "ExtGState", f"<< /Mode << {key} >> >>")
            doc.update_stream(content, b"/Mode gs\n" + doc.xref_stream(content))
        with pytest.raises(ValueError, match="text colours"):
            night.paint_colours(page, night.paint_log(page))
        assert _regions(page) is None


@pytest.mark.parametrize("failure", ["conversion", "incomplete", "errors", "interpreter"])
def test_observer_errors_retain_rotation_and_close_device(monkeypatch, failure):
    with pdf.open(stream=_mixed(90, 1.25)) as doc:
        page = doc[0]
        before = _objects(doc)
        native = pdf.mupdf
        closed = []
        close = native.fz_close_device
        run = native.fz_run_page

        def closing_device(device):
            close(device)
            if isinstance(device, paint_colours._Paint):
                closed.append(device.failed)

        def failed_conversion(*args):
            raise RuntimeError("Synthetic colour conversion failure")

        def failed_run(source, device, *args):
            if isinstance(device, paint_colours._Paint):
                raise RuntimeError("Synthetic read error")
            return run(source, device, *args)

        monkeypatch.setattr(native, "fz_close_device", closing_device)
        if failure == "conversion":
            monkeypatch.setattr(native, "ll_fz_convert_color", failed_conversion)
        elif failure == "interpreter":
            monkeypatch.setattr(native, "fz_run_page", failed_run)
        else:
            monkeypatch.setattr(native.FzCookie, failure, lambda self: 1)
        assert _regions(page) is None
        assert closed == [failure == "conversion"]
        assert page.rotation == 90
        assert _objects(doc) == before


def test_colour_comparison_budget_keeps_dense_page_original():
    with pdf.open() as doc:
        page = doc.new_page()
        for index in range(65):
            if index == 64:
                assert len(_regions(page)) == 64
            page.insert_text((25, 15 + 10 * index), f"A{index}", fontsize=6, color=(1, 0, 0))
        assert _regions(page) is None


def test_zoom_cache_binds_to_revision_and_cannot_be_edited_by_a_client(session, monkeypatch):
    observed = []
    inspect = night.protected_regions

    def checked(page, textpage):
        observed.append((page.number, page.rotation))
        return inspect(page, textpage)

    monkeypatch.setattr(night, "protected_regions", checked)
    assert session._regions is None
    first = session.render(1, 1, night=True)[0]["night_regions"]
    assert first
    expected = [box[:] for box in first]
    first[0][0] = 0
    session.render(0, 1, night=True)
    assert session.render(1, 2, night=True)[0]["night_regions"] == expected
    assert observed == [(1, 0), (0, 0)]
    for action, angle in (("rotate", 90), ("undo", 0), ("redo", 90)):
        session.edit(action, 1, Event(), lambda *_: None, angle=90)
        boxes = session.render(1, 1, night=True)[0]["night_regions"]
        assert (boxes == expected) == (angle == 0)
        assert observed[-1] == (1, angle)
    assert len(observed) == 5


def test_region_cache_evicts_old_pages_and_remembers_fallback(tmp_path, monkeypatch):
    path = tmp_path / "book.pdf"
    with pdf.open() as doc:
        for _ in range(10):
            doc.new_page(width=144, height=180)
        doc.save(path)
    seen = []

    def declined(page, textpage):
        seen.append(page.number)

    monkeypatch.setattr(night, "protected_regions", declined)
    with closing(Session(path)) as book:
        for i in (*range(8), 0, 8, 0, 1):
            assert book.render(i, 1, night=True)[0]["night_regions"] is None
        assert seen == [*range(9), 1]
