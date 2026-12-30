"""Independent display geometry and RGB checks on small generated pages."""

from threading import Event

import pymupdf as pdf
import pytest
from PIL import Image, ImageChops

from core.compare_pixels import assess
from tests.print_reference import RED, TEAL, WHITE, make_source
from tests.test_ink import _ticket
from tests.test_word_grid import _objects


def paired(left, right, expected):
    assert assess(left, right, Event()) == expected
    code, data, pair = assess(left, right, Event(), preview=True)
    assert code == expected
    assert data.keys() == {"width", "height", "left", "right", "boxes"}
    assert (data["width"], data["height"]) == (pair.width, pair.height)
    assert pair.width == 2 * max(data["left"][0], data["right"][0]) <= 3072
    assert pair.height == max(data["left"][1], data["right"][1]) <= 1536
    assert not pair.alpha and pair.n == 3 and pair.stride == pair.width * 3
    assert bool(data["boxes"]) == (expected == "D")
    return data, pair


def compare_samples(before, after):
    """Insert exactly one source pixel per rendered pixel at the 1536 px cap."""
    with pdf.open() as doc:
        for image in (before, after):
            page = doc.new_page(width=image.width, height=image.height)
            pix = pdf.Pixmap(pdf.csRGB, image.width, image.height, image.tobytes(), False)
            page.insert_image(page.rect, pixmap=pix)
        data, pair = paired(doc[0], doc[1], "D")
    # The output pixels must remain usable after both pages have been dropped.
    w, h = before.size
    with Image.frombytes("RGB", (pair.width, pair.height), pair.samples_mv) as strips:
        assert strips.crop((0, 0, w, h)).tobytes() == before.tobytes()
        assert strips.crop((w, 0, w * 2, h)).tobytes() == after.tobytes()
    boxes = data["boxes"]
    assert 1 <= len(boxes) <= 576
    with ImageChops.difference(before, after) as changed:
        for box in boxes:
            x, y, r, b = box
            assert all(type(v) is int for v in box)
            assert 0 <= x < r <= w and 0 <= y < b <= h
            changed.paste((0, 0, 0), tuple(box))
        assert not changed.getbbox(), "Some changed pixels are outside every region"
    return boxes


def test_single_channel_corners_equal_luminance_and_tile_seams():
    before = Image.new("RGB", (1536, 97), WHITE)
    before.putpixel((320, 20), (255, 0, 0))
    after = before.copy()
    after.putpixel((0, 0), (254, 255, 255))
    after.putpixel((110, 3), TEAL)
    after.putpixel((320, 20), (0, 130, 0))
    assert before.convert("L").getpixel((320, 20)) == after.convert("L").getpixel((320, 20))
    after.paste((0, 0, 0), (637, 63, 642, 66))
    after.putpixel((1535, 96), (255, 255, 254))
    assert compare_samples(before, after) == [
        [0, 0, 1, 1],
        [110, 3, 111, 4],
        [320, 20, 321, 21],
        [637, 63, 642, 66],
        [1535, 96, 1536, 97],
    ]


def test_dense_change_and_many_isolated_pixels_need_few_borders():
    before = Image.new("RGB", (1536, 768), WHITE)
    after = Image.new("RGB", before.size, TEAL)
    assert compare_samples(before, after) == [[0, 0, *before.size]]
    after = before.copy()
    for x in range(0, before.width, 128):
        for y in range(0, before.height, 128):
            after.putpixel((x, y), RED)
    assert len(compare_samples(before, after)) <= 64


def test_diagram_hairline_in_rotated_display_coordinates():
    with pdf.open() as doc:
        for color in ((1, 0, 0), (0, 0, 1)):
            page = doc.new_page(width=768, height=96)
            page.draw_line((32, 21.5), (432, 21.5), width=0.25, color=color)
            page.set_rotation(90)
        data, pair = paired(doc[0], doc[1], "D")
        assert data["left"] == data["right"] == [192, 1536]
        # At 2 px/pt the rotated line lies at x=149, from y=64 through y=864.
        (box,) = data["boxes"]
        assert box == pytest.approx([149, 64, 149, 864], abs=1)
        with Image.frombytes("RGB", (384, 1536), pair.samples_mv) as seen:
            left = seen.crop((0, 0, 192, 1536))
            right = seen.crop((192, 0, 384, 1536))
            assert ImageChops.difference(left, right).getbbox() == tuple(box)


def test_common_scale_crop_user_unit_rotation_and_white_padding():
    with pdf.open() as doc:
        for w, h, angle in [(96, 50, 0), (68, 48, 90)]:
            page = doc.new_page(width=w + 20, height=h + 20)
            page.draw_rect(page.rect, color=None, fill=(0, 0.5, 1))
            page.draw_rect((10, 10, 19, 15), color=None, fill=(1, 0, 0))
            page.set_cropbox((10, 10, w + 10, h + 10))
            doc.xref_set_key(page.xref, "UserUnit", "2")
            page.set_rotation(angle)
        before = _objects(doc)
        data, pair = paired(doc[0], doc[1], "G")
        assert data["left"] == [1536, 800] and data["right"] == [768, 1088]
        with Image.frombytes("RGB", (3072, 1088), pair.samples_mv) as seen:
            for page, x in [(doc[0], 0), (doc[1], 1536)]:
                ref = page.get_pixmap(matrix=pdf.Matrix(8, 8), annots=True)
                assert seen.crop((x, 0, x + ref.width, ref.height)).tobytes() == ref.samples
            assert seen.crop((0, 800, 1536, 1088)).getextrema() == ((255, 255),) * 3
            assert seen.crop((2304, 0, 3072, 1088)).getextrema() == ((255, 255),) * 3
        assert before == _objects(doc)


def test_equal_screen_annotation_intent_and_no_document_mutation(tmp_path):
    source = make_source(tmp_path / "Annotations.pdf")
    raw = source.read_bytes()
    with pdf.open(source) as left, pdf.open(source) as right:
        before = _objects(left), _objects(right)
        data, pair = paired(left[1], right[1], "=")
        w, h = data["left"]
        assert data["right"] == [w, h]
        with Image.frombytes("RGB", (2 * w, h), pair.samples_mv) as seen:
            for x in (0, w):
                upright = seen.crop((x, 0, x + w, h)).rotate(90, expand=True)
                for p, color in zip((0.2, 0.4, 0.6, 0.8), (RED, TEAL, WHITE, WHITE), strict=True):
                    point = int(p * upright.width), int(0.68 * upright.height)
                    assert upright.getpixel(point) == pytest.approx(color, abs=2)
        assert not left.is_dirty and not right.is_dirty
        assert before == (_objects(left), _objects(right))
    assert source.read_bytes() == raw


def test_rotation_and_small_physical_change_outweigh_white_pixels():
    with pdf.open() as doc:
        for width in (256, 256, 255.99):
            doc.new_page(width=width, height=48)
        doc[1].set_rotation(180)
        for index in (1, 2):
            data, pair = paired(doc[0], doc[index], "G")
            assert data["left"] == data["right"] and pair.samples.count(255) == len(pair.samples_mv)


@pytest.mark.parametrize("working", [False, True])
def test_one_side_absent_skips_render_until_preview(working, monkeypatch):
    with pdf.open() as doc:
        page = doc.new_page(width=288, height=72)
        page.draw_rect(page.rect, fill=(0, 0, 0), color=None)
        sides = (page, None) if working else (None, page)
        expected = "W" if working else "S"
        with monkeypatch.context() as patch:
            patch.setattr(pdf.Page, "get_pixmap", lambda *a, **k: pytest.fail("Rendered a tail"))
            assert assess(*sides, Event()) == expected
        _, data, pix = assess(*sides, Event(), preview=True)
        assert data["left" if working else "right"] == [1536, 384]
        assert data["right" if working else "left"] == [0, 0]
        assert not data["boxes"]
        assert pix.pixel(12 if working else 1548, 12) == (0, 0, 0)
        assert pix.pixel(1548 if working else 12, 12) == WHITE


@pytest.mark.parametrize("preview", [False, True])
def test_refuse_unsupported_ink_rotation_extent_and_missing_pair(preview):
    with pdf.open(stream=_ticket(True)) as spot, pdf.open() as doc:
        for _ in range(5):
            doc.new_page(width=256, height=48)
        doc.xref_set_key(doc.page_xref(1), "Rotate", "45")
        doc.xref_set_key(doc.page_xref(2), "UserUnit", "10000")
        doc.xref_set_key(doc.page_xref(3), "UserUnit", "-1")
        doc.xref_set_key(doc.page_xref(4), "CropBox", "[20 20 20 20]")
        for invalid in (spot[0], doc[1], doc[2], doc[3], doc[4]):
            for pair in ((doc[0], invalid), (invalid, doc[0])):
                with pytest.raises(ValueError):
                    assess(*pair, Event(), preview=preview)
        with pytest.raises(ValueError):
            assess(None, None, Event(), preview=preview)


def test_cancel_after_first_render_never_returns_a_partial_pair(monkeypatch):
    stop = Event()
    render = pdf.Page.get_pixmap
    calls = []

    def interrupt(page, **opts):
        result = render(page, **opts)
        calls.append(page.number)
        stop.set()
        return result

    with pdf.open() as doc:
        doc.new_page(width=240, height=48)
        doc.new_page(width=240, height=48)
        monkeypatch.setattr(pdf.Page, "get_pixmap", interrupt)
        with pytest.raises(InterruptedError):
            assess(doc[0], doc[1], stop, preview=True)
        assert calls == [0]


def test_scans_skip_overlay_work_and_preview_cancels_between_bands(monkeypatch):
    calls = []
    stop = Event()
    difference = ImageChops.difference

    def interrupt(a, b):
        calls.append(a.height)
        stop.set()
        return difference(a, b)

    with pdf.open() as doc:
        doc.new_page(width=288, height=72)
        page = doc.new_page(width=288, height=72)
        page.draw_rect(page.rect, fill=(0, 0, 0), color=None)
        monkeypatch.setattr(ImageChops, "difference", interrupt)
        assert assess(doc[0], doc[1], stop) == "D" and not calls
        with pytest.raises(InterruptedError):
            assess(doc[0], doc[1], stop, preview=True)
        assert calls == [64]
