"""Independent edge checks for page-local replacement of one image draw."""

import io
from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageChops
from pypdf import PdfReader

from core.editing import images
from core.engine import Session
from core.recovery import RecoveryError

LEFT = (20, 24, 80, 84)
RIGHT = (120, 24, 180, 84)
BLUE = (0, 0, 255)
RED = (255, 0, 0)
GREEN = (0, 128, 0)


def png(rgb, mode="RGB"):
    target = io.BytesIO()
    Image.new(mode, (40, 40), rgb).save(target, format="PNG")
    return target.getvalue()


@pytest.fixture
def blue(tmp_path):
    result = tmp_path / "blue.png"
    result.write_bytes(png(BLUE))
    return result


def stream(doc, data):
    ref = doc.get_new_xref()
    doc.update_object(ref, "<<>>")
    doc.update_stream(ref, data)
    return ref


def repeated(path):
    """One indirect stream array and resource dictionary, two page owners.

    The very same image drawing stream runs twice under different transforms.
    Mutating it in place would change all four appearances.
    """
    with pdf.open() as doc:
        first = doc.new_page(width=260, height=180)
        first.insert_image(LEFT, stream=png(RED))
        first.insert_text((12, 140), "Invoice 3456")
        image, text = first.get_contents()
        shift = stream(doc, b"\nq 1 0 0 1 100 0 cm\n")
        restore = stream(doc, b"\nQ\n")
        refs = [image, shift, image, restore, text]
        array = doc.get_new_xref()
        doc.update_object(array, "[" + " ".join(f"{ref} 0 R" for ref in refs) + "]")
        resources = doc.xref_get_key(first.xref, "Resources")[1]
        doc.xref_set_key(first.xref, "Contents", f"{array} 0 R")
        second = doc.new_page(width=260, height=180)
        doc.xref_set_key(second.xref, "Resources", resources)
        doc.xref_set_key(second.xref, "Contents", f"{array} 0 R")
        doc.save(path)
    return path


def edit(session, kind, index=0, **options):
    return session.edit(kind, index, Event(), lambda *_: None, **options)


def identify(page, box):
    found = [
        (item["xref"], placement["occurrence"])
        for item in images(page)
        for placement in item["placements"]
        if placement["rect"] == pytest.approx(box, abs=0.01)
    ]
    [(ref, index)] = found
    assert type(index) is int and type(ref) is int and ref > 0
    return dict(xref=ref, occurrence=index)


def pixels(path):
    with pdfium.PdfDocument(path) as document:
        return [page.render().to_pil().convert("RGB") for page in document]


def verify(image, expected, color, box):
    assert ImageChops.difference(image, expected).getbbox() == box
    assert image.crop(box).getcolors() == [((box[2] - box[0]) * (box[3] - box[1]), color)]


def inherit(source, output, *, explicit_null=False):
    """Move the resource dictionary up to the page tree and share XObjects indirectly."""
    with pdf.open(source) as doc:
        resources = doc.xref_get_key(doc[0].xref, "Resources")[1]
        owner = int(resources.split()[0])
        objects = doc.get_new_xref()
        doc.update_object(objects, doc.xref_get_key(owner, "XObject")[1])
        doc.xref_set_key(owner, "XObject", f"{objects} 0 R")
        parent = int(doc.xref_get_key(doc[0].xref, "Parent")[1].split()[0])
        doc.xref_set_key(parent, "Resources", resources)
        for page in doc:
            if explicit_null:
                doc.xref_set_key(page.xref, "Resources", "null")
            else:
                data = doc.xref_object(page.xref).replace(f"/Resources {resources}", "")
                doc.update_object(page.xref, data)
        doc.save(output)
    return output


def test_inherited_resources_and_indirect_xobjects_stay_page_local(tmp_path, blue):
    path = inherit(repeated(tmp_path / "direct.pdf"), tmp_path / "indirect.pdf")
    result = tmp_path / "local.pdf"
    with closing(Session(path)) as session:
        assert "Resources" not in session.doc.xref_get_keys(session.doc[0].xref)
        edit(session, "image", path=str(blue), **identify(session.doc[0], LEFT))
        session.save(result, Event())
    first, second = pixels(path)
    changed, untouched = pixels(result)
    assert first.getpixel((45, 45)) == RED
    verify(changed, first, BLUE, LEFT)
    assert second.tobytes() == untouched.tobytes()


def test_explicit_null_resources_are_refused_despite_mupdf_inheritance(tmp_path, blue):
    path = inherit(repeated(tmp_path / "direct.pdf"), tmp_path / "null.pdf", explicit_null=True)
    original = path.read_bytes()
    with closing(Session(path)) as session:
        page = session.doc[0]
        assert "Resources" in session.doc.xref_get_keys(page.xref)
        assert session.doc.xref_get_key(page.xref, "Resources")[0] == "null"
        assert page.get_pixmap().pixel(45, 45) == RED
        ref = page.get_images()[0][0]
        assert not any(item["placements"] for item in images(page))
        with pytest.raises(ValueError, match="null"):
            edit(session, "image", path=str(blue), xref=ref, occurrence=0)
        assert not session.state()["dirty"]
    assert path.read_bytes() == original and not list(tmp_path.rglob("*.dpapi"))


def test_null_resource_guard_also_covers_intermediate_page_tree_nodes(tmp_path, blue):
    base = inherit(repeated(tmp_path / "direct.pdf"), tmp_path / "base.pdf")
    path = tmp_path / "null-parent.pdf"
    with pdf.open(base) as doc:
        first, second = doc[0].xref, doc[1].xref
        parent = int(doc.xref_get_key(first, "Parent")[1].split()[0])
        middle = doc.get_new_xref()
        doc.update_object(
            middle,
            f"<< /Type /Pages /Parent {parent} 0 R /Kids [{first} 0 R {second} 0 R]"
            " /Count 2 /Resources null >>",
        )
        doc.xref_set_key(parent, "Kids", f"[{middle} 0 R]")
        for ref in (first, second):
            doc.xref_set_key(ref, "Parent", f"{middle} 0 R")
        doc.save(path)
    with closing(Session(path)) as session:
        page = session.doc[0]
        assert "Resources" not in session.doc.xref_get_keys(page.xref)
        assert page.get_pixmap().pixel(45, 45) == RED
        assert not any(item["placements"] for item in images(page))
        with pytest.raises(ValueError, match="null"):
            edit(session, "image", xref=page.get_images()[0][0], path=str(blue), occurrence=0)
        assert not session.state()["dirty"]


def test_shared_content_stream_and_array_are_detached_for_one_draw(tmp_path, blue):
    path = repeated(tmp_path / "owners.pdf")
    source = path.read_bytes()
    control = pixels(path)
    output = tmp_path / "local.pdf"
    with closing(Session(path)) as session:
        doc = session.doc
        assert doc.xref_get_key(doc[0].xref, "Contents") == doc.xref_get_key(
            doc[1].xref, "Contents"
        )
        assert doc[0].get_contents()[0] == doc[0].get_contents()[2]
        left = identify(doc[0], LEFT)
        right = identify(doc[0], RIGHT)
        assert left["xref"] == right["xref"] and left["occurrence"] != right["occurrence"]
        edit(session, "image", path=str(blue), **right)
        assert identify(session.doc[0], LEFT)["xref"] == left["xref"]
        assert identify(session.doc[0], RIGHT)["xref"] != left["xref"]
        # Ensure the recovery record is the only remaining source of blue pixels.
        blue.write_bytes(png(GREEN))
    with closing(Session(path)) as session:
        [candidate] = session.journal.scan()
        session.recover(candidate["id"], Event())
        assert session.doc[0].get_pixmap().pixel(145, 45) == BLUE
        edit(session, "undo")
        assert session.doc[0].get_pixmap().pixel(145, 45) == RED
        edit(session, "redo")
        session.save(output, Event())
    assert not list(tmp_path.rglob("*.dpapi")) and source == path.read_bytes()
    result = pixels(output)
    verify(result[0], control[0], BLUE, RIGHT)
    assert result[1].tobytes() == control[1].tobytes()
    assert [p.extract_text().strip() for p in PdfReader(output, strict=True).pages] == [
        "Invoice 3456",
        "Invoice 3456",
    ]


def test_duplicate_move_and_two_distinct_local_replacements(tmp_path, blue):
    path = repeated(tmp_path / "duplicate.pdf")
    control = pixels(path)
    output = tmp_path / "reordered.pdf"
    green = tmp_path / "green.png"
    green.write_bytes(png(GREEN))
    with closing(Session(path)) as session:
        edit(session, "duplicate")
        edit(session, "image", 1, path=str(blue), **identify(session.doc[1], LEFT))
        edit(session, "move", 1, target=2)
        edit(session, "image", 0, path=str(green), **identify(session.doc[0], RIGHT))
        edit(session, "undo")
        edit(session, "redo")
        session.save(output, Event())
    first, second, third = pixels(output)
    verify(first, control[0], GREEN, RIGHT)
    assert second.tobytes() == control[1].tobytes()
    verify(third, control[0], BLUE, LEFT)


def test_later_all_uses_change_excludes_previous_local_draw(tmp_path, blue):
    path = repeated(tmp_path / "all-after-one.pdf")
    output = tmp_path / "combined.pdf"
    green = tmp_path / "green.png"
    green.write_bytes(png(GREEN))
    with closing(Session(path)) as session:
        old = identify(session.doc[0], LEFT)
        edit(session, "image", path=str(blue), **old)
        before = session.state()
        with pytest.raises(ValueError):
            edit(session, "image", path=str(green), **old)
        assert session.state() == before
        edit(session, "image", xref=old["xref"], path=str(green))
        session.save(output, Event())
    first, second = pixels(output)
    expected, other = pixels(path)
    for image, color in [(expected, BLUE), (other, GREEN)]:
        image.paste(color, LEFT)
        image.paste(GREEN, RIGHT)
    assert first.tobytes() == expected.tobytes()
    assert second.tobytes() == other.tobytes()


def test_lookalike_tokens_in_comments_and_strings_do_not_count(tmp_path, blue):
    source = tmp_path / "tokens.pdf"
    result = tmp_path / "rewritten.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=260, height=180)
        page.insert_text((20, 140), "labels")
        image = page.insert_image(LEFT, stream=png(RED))
        page.insert_image(RIGHT, xref=image)
        # The literal text, comment and real operators use the same names.
        assert {r[7] for r in page.get_images()} == {"fzImg0", "fzImg1"}
        doc.update_stream(
            page.get_contents()[0],
            b"% /fzImg1 Do BI ID EI /fzImg0 Do\r\n"
            b"q BT /helv 10 Tf 12 40 Td (Literal \\( /fzImg0 Do \\) /fzImg1 Do) Tj ET Q\n",
        )
        page.set_cropbox(pdf.Rect(10, 10, 250, 170))
        page.set_rotation(90)
        doc.save(source)
    # The right square is 110..170 by 14..74 after cropping and before rotation.
    right = (86, 110, 146, 170)
    with closing(Session(source)) as session:
        [item] = images(session.doc[0])
        assert len(item["placements"]) == 2
        edit(session, "image", path=str(blue), **identify(session.doc[0], right))
        session.save(result, Event())
    verify(pixels(result)[0], pixels(source)[0], BLUE, right)
    page = PdfReader(result, strict=True).pages[0]
    assert page.rotation == 90
    assert page.extract_text().strip() == "Literal ( /fzImg0 Do ) /fzImg1 Do"


def test_equal_pixel_streams_do_not_alias_different_resource_objects(tmp_path, blue):
    path = tmp_path / "equal.pdf"
    result = tmp_path / "selected.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=260, height=180)
        first = page.insert_image(LEFT, stream=png(RED))
        page.insert_image(RIGHT, xref=first)
        other = doc.get_new_xref()
        doc.update_object(other, "<<>>")
        doc.xref_copy(first, other)
        resources = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
        doc.xref_set_key(resources, "XObject/fzImg1", f"{other} 0 R")
        doc.save(path)
    with closing(Session(path)) as session:
        assert identify(session.doc[0], LEFT)["xref"] == first
        right = identify(session.doc[0], RIGHT)
        assert right["xref"] == other
        edit(session, "image", path=str(blue), **right)
        session.save(result, Event())
    verify(pixels(result)[0], pixels(path)[0], BLUE, RIGHT)


def test_invalid_occurrences_never_fall_back_to_all_and_failed_write_is_atomic(
    tmp_path, blue, monkeypatch
):
    path = repeated(tmp_path / "invalid.pdf")
    with closing(Session(path)) as session:
        edit(session, "duplicate", 1)
        edit(session, "rotate", 1, angle=90)
        edit(session, "undo")
        before = session.state()
        [journal] = tmp_path.rglob("*.dpapi")
        raw = journal.read_bytes()
        right = identify(session.doc[0], RIGHT)
        for occurrence in [None, -1, 10**12, True, False, 0.0, "1"]:
            with pytest.raises(ValueError):
                edit(session, "image", path=str(blue), xref=right["xref"], occurrence=occurrence)
            assert before == session.state() and journal.read_bytes() == raw

        def fail(*args, **kwargs):
            raise RecoveryError("Out of space")

        with monkeypatch.context() as patch:
            patch.setattr(session.journal, "write", fail)
            with pytest.raises(RecoveryError, match="Out of space"):
                edit(session, "image", path=str(blue), **right)
        assert session.state() == before and journal.read_bytes() == raw
        assert session.doc[0].get_pixmap().pixel(145, 45) == RED
        edit(session, "redo")
        assert session.doc[1].rotation == 90


@pytest.mark.parametrize("appearance", ["soft-mask", "color-key", "inline", "form"])
def test_unsupported_content_cannot_silently_trigger_global_edit(tmp_path, blue, appearance):
    path = tmp_path / "guard.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=260, height=180)
        data = png((*RED, 120), "RGBA") if appearance == "soft-mask" else png(RED)
        ref = page.insert_image(LEFT, stream=data)
        page.insert_image(RIGHT, xref=ref)
        if appearance == "color-key":
            doc.xref_set_key(ref, "Mask", "[0 0 0 0 0 0]")
        elif appearance == "inline":
            target = page.get_contents()[0]
            inline = b"q 10 0 0 10 10 10 cm BI /W 1 /H 1 /BPC 8 /CS /RGB ID \xff\xff\xff EI Q\n"
            doc.update_stream(target, inline + doc.xref_stream(target))
        elif appearance == "form":
            with pdf.open() as other:
                other.new_page(width=100, height=100).insert_image(LEFT, stream=data)
                page.show_pdf_page(pdf.Rect(190, 80, 255, 165), other, 0)
        doc.save(path)
    with closing(Session(path)) as session:
        before = session.state()
        assert not any(item.get("placements") for item in images(session.doc[0]))
        with pytest.raises(ValueError):
            edit(session, "image", path=str(blue), xref=ref, occurrence=0)
        if appearance in ("soft-mask", "color-key"):
            assert "Masked" in images(session.doc[0])[0]["blocked"]
            with pytest.raises(ValueError, match="Masked"):
                edit(session, "image", path=str(blue), xref=ref)
        assert session.state() == before
    assert not list(tmp_path.rglob("*.dpapi"))


@pytest.mark.parametrize("single", [False, True])
def test_explicitly_unmasked_image_stays_editable(tmp_path, blue, single):
    path = tmp_path / "plain.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=260, height=180)
        ref = page.insert_image(LEFT, stream=png(RED))
        doc.xref_set_key(ref, "ImageMask", "false")
        doc.save(path)
    with closing(Session(path)) as session:
        (item,) = images(session.doc[0])
        assert "blocked" not in item
        options = dict(occurrence=0) if single else {}
        edit(session, "image", path=str(blue), xref=ref, **options)
        assert session.doc[0].get_pixmap().pixel(45, 54) == BLUE


@pytest.mark.parametrize("mode", ["invisible", "covered", "zero-opacity"])
def test_shared_text_protection_applies_to_local_replacement(tmp_path, blue, mode):
    path = tmp_path / "hidden.pdf"
    with pdf.open() as doc:
        first = doc.new_page(width=260, height=180)
        ref = first.insert_image(LEFT, stream=png(RED))
        second = doc.new_page(width=260, height=180)
        second.insert_image(RIGHT, xref=ref)
        second.insert_text(
            (124, 49),
            "OLD",
            fontsize=12,
            render_mode=3 if mode == "invisible" else 0,
            overlay=mode != "covered",
            fill_opacity=0 if mode == "zero-opacity" else 1,
        )
        doc.save(path)
    with closing(Session(path)) as session:
        target = identify(session.doc[0], LEFT)
        before = session.state()
        with pytest.raises(ValueError, match="OCR|invisible|hidden"):
            edit(session, "image", path=str(blue), **target)
        assert before == session.state() and session.doc[1].search_for("OLD")
        assert session.doc[0].get_pixmap().pixel(45, 54) == RED


def test_coincident_image_placements_cannot_offer_an_invisible_edit(tmp_path, blue):
    path = tmp_path / "overlap.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=260, height=180)
        ref = page.insert_image(LEFT, stream=png(RED))
        page.insert_image(LEFT, xref=ref)
        doc.save(path)
    with closing(Session(path)) as session:
        before = session.state()
        assert not any(item["placements"] for item in images(session.doc[0]))
        for occurrence in (0, 1):
            with pytest.raises(ValueError):
                edit(session, "image", xref=ref, occurrence=occurrence, path=str(blue))
        assert before == session.state()
        edit(session, "image", xref=ref, path=str(blue))
        result = tmp_path / "all.pdf"
        session.save(result, Event())
    verify(pixels(result)[0], pixels(path)[0], BLUE, LEFT)


@pytest.mark.parametrize("cover", ["clip", "opaque-vector"])
def test_full_occlusion_declines_edit_but_not_visible_sibling(tmp_path, blue, cover):
    path = tmp_path / "covered.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=260, height=180)
        ref = page.insert_image(LEFT, stream=png(RED))
        page.insert_image(RIGHT, xref=ref)
        if cover == "clip":
            first = page.get_contents()[0]
            raw = b"q 0 0 4 4 re W n\n" + doc.xref_stream(first) + b"\nQ\n"
            doc.update_stream(first, raw)
        else:
            page.draw_rect((0, 0, 90, 90), fill=(1, 1, 1))
        doc.save(path)
    [original] = pixels(path)
    assert original.getpixel((45, 45)) == (255, 255, 255)
    output = tmp_path / "sibling.pdf"
    with closing(Session(path)) as session:
        before = session.state()
        with pytest.raises(ValueError):
            edit(session, "image", xref=ref, occurrence=0, path=str(blue))
        assert before == session.state() and not list(tmp_path.rglob("*.dpapi"))
        edit(session, "image", path=str(blue), **identify(session.doc[0], RIGHT))
        session.save(output, Event())
    verify(pixels(output)[0], original, BLUE, RIGHT)
