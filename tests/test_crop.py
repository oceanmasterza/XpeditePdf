"""Independent PDFium checks for direct image clip and safe replay."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import ImageChops
from pypdf import PdfReader

from core import crop
from core.engine import Session

TRANSFORMS = (
    "120 0 0 80 30 120",
    "-120 0 0 80 150 120",
    "120 0 0 -80 30 200",
    "-120 0 0 -80 150 200",
    "0 80 -120 0 150 120",
    "0 -80 -120 0 150 200",
    "0 80 120 0 30 120",
    "0 -80 120 0 30 200",
)
TRIM = [100, 250, 200, 125]


def fixture(
    path, rotation=0, transform=TRANSFORMS[0], prefix=b"", before=b"", after=b"", occluded=False
):
    """Two pages share the same indirect Contents array and the same image twice."""
    with pdf.open() as doc:
        first = doc.new_page(width=360, height=240)
        samples = bytes(
            v
            for j in range(8)
            for i in range(12)
            for v in (21 + 19 * i, 15 + 28 * j, 61 + 7 * (i + j))
        )
        ref = first.insert_image(
            (30, 40, 150, 120), pixmap=pdf.Pixmap(pdf.csRGB, 12, 8, samples, False)
        )
        first.insert_text((35, 193), "Inspection 902")
        ink, text = first.get_contents()
        name = first.get_images(full=True)[0][7].encode("ascii")
        call = b"/" + name + b" % /FalseName Do Q\n% Do\nDo"
        doc.update_stream(ink, transform.encode() + b" cm" + call + b"\n")

        def stream(data):
            n = doc.get_new_xref()
            doc.update_object(n, "<<>>")
            doc.update_stream(n, data)
            return n

        opening = stream(b"q\n")
        close = stream(b"Q\n")
        shift = stream(b"q 1 0 0 1 180 0 cm\n" + before)
        suffix = stream(after + b"\nQ\n")
        slotrefs = [stream(prefix + b"\nn\n"), opening, ink, close, shift, ink, suffix, text]
        if occluded:
            slotrefs.append(stream(b"q 0 0 0 rg 200 100 135 105 re f Q"))
        array = doc.get_new_xref()
        doc.update_object(array, "[" + " ".join(f"{x} 0 R" for x in slotrefs) + "]")
        resources = doc.xref_get_key(first.xref, "Resources")[1]
        doc.xref_set_key(first.xref, "Contents", f"{array} 0 R")
        first.set_rotation(rotation)
        second = doc.new_page(width=360, height=240)
        doc.xref_set_key(second.xref, "Resources", resources)
        doc.xref_set_key(second.xref, "Contents", f"{array} 0 R")
        doc.save(path, use_objstms=1)
    return dict(xref=ref, occurrence=1, trim=TRIM.copy())


def render(path, index):
    with (
        closing(pdfium.PdfDocument(path)) as doc,
        closing(doc[index]) as p,
        closing(p.render(scale=2)) as bitmap,
        closing(bitmap.to_pil()) as image,
    ):
        return image.convert("RGB")


def expected(path, r):
    original = render(path, 0)
    rect = {
        0: (210, 40, 330, 120),
        90: (120, 210, 200, 330),
        180: (30, 120, 150, 200),
        270: (40, 30, 120, 150),
    }[r]
    x0, y0, x1, y1 = box = tuple(2 * x for x in rect)
    keep = (x0 + (x1 - x0) // 10, y0 + (y1 - y0) // 4, x1 - (x1 - x0) // 5, y1 - (y1 - y0) // 8)
    wanted = original.copy()
    wanted.paste((255, 255, 255), box)
    wanted.paste(original.crop(keep), keep)
    assert wanted.tobytes() != original.tobytes()
    return wanted


def verify(src, out, rotation):
    wanted = expected(src, rotation)
    assert ImageChops.difference(render(out, 0), wanted).getbbox() is None
    assert render(src, 1).tobytes() == render(out, 1).tobytes()
    with (
        closing(PdfReader(src, strict=True)) as original,
        closing(PdfReader(out, strict=True)) as copied,
    ):
        assert len(original.pages) == len(copied.pages) == 2
        for i in range(2):
            a, b = original.pages[i], copied.pages[i]
            assert a.rotation == b.rotation
            assert a.extract_text().strip() == b.extract_text().strip() == "Inspection 902"
            (aimg,) = a["/Resources"]["/XObject"].values()
            (bimg,) = b["/Resources"]["/XObject"].values()
            assert aimg.get_object().get_data() == bimg.get_object().get_data()
            sa = [x.get_object().get_data() for x in a["/Contents"]]
            sb = [x.get_object().get_data() for x in b["/Contents"]]
            assert len(sa) == len(sb)
            assert [k for k, (x, y) in enumerate(zip(sa, sb, strict=True)) if x != y] == (
                [5] if i == 0 else []
            )
            assert sa[2] == sa[5] == sb[2]
            if not i:
                assert b" re W n\n" in sb[5] and b"% /FalseName Do Q\n% Do\nDo" in sb[5]


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("transform", TRANSFORMS)
def test_visible_crop(tmp_path, rotation, transform):
    src, out = tmp_path / "input.pdf", tmp_path / "output.pdf"
    op = fixture(src, rotation, transform)
    with pdf.open(src) as doc:
        crop.apply(doc, doc[0], op, Event())
        doc.save(out, garbage=1)
    verify(src, out, rotation)


@pytest.mark.parametrize(
    "before", [b"n\n", b"10 10 m 20 20 l n\n", b"q 0 0 360 240 re W n Q\n", b"1 2 3 4 re S\n"]
)
def test_ended_paths_are_safe(tmp_path, before):
    src, out = tmp_path / "in.pdf", tmp_path / "out.pdf"
    op = fixture(src, before=before)
    with pdf.open(src) as doc:
        crop.apply(doc, doc[0], op, Event())
        doc.save(out, garbage=1)
    verify(src, out, 0)


@pytest.mark.parametrize(
    "before",
    [
        b"30 40 m 50 40 l\n",
        b"0 0 360 240 re W\n",
        b"0 0 360 240 re W n\n",
        b"50 125 40 40 re W* n\n",
        b"q 30 40 m Q\n",
    ],
)
def test_active_paths_and_clips_refused(tmp_path, before):
    src = tmp_path / "in.pdf"
    op = fixture(src, before=before)
    with pdf.open(src) as doc:
        with pytest.raises(ValueError):
            crop.apply(doc, doc[0], op, Event())


@pytest.mark.parametrize("transform", ["120 10 0 80 30 120", "120 0 0 80 100 120"])
def test_skew_and_partial_page_refused(tmp_path, transform):
    src = tmp_path / "in.pdf"
    op = fixture(src, transform=transform)
    with pdf.open(src) as doc:
        with pytest.raises(ValueError):
            crop.apply(doc, doc[0], op, Event())


@pytest.mark.parametrize(
    "trim",
    [
        [0] * 4,
        [True, 0, 0, 0],
        [0, 0, 0.1, 0],
        [0, -1, 0, 0],
        [0, 1000, 0, 0],
        [500, 0, 500, 0],
        [0, 1, 0, 999],
        [1, 2, 3],
        None,
    ],
)
def test_invalid_trim(trim):
    with pytest.raises(ValueError):
        crop.validate(dict(trim=trim, xref=1, occurrence=0))


def edit(s, kind, **opts):
    return s.edit(kind, 0, Event(), lambda *_: None, **opts)


def test_undo_recovery_and_recrop(tmp_path):
    src, out = tmp_path / "input.pdf", tmp_path / "result.pdf"
    op = fixture(src, 90, TRANSFORMS[5])
    original = src.read_bytes()
    with closing(Session(src)) as s:
        edit(s, "crop_image", **op)
        op["trim"][0] = 999
        assert s.past[-1]["trim"] == TRIM
        state = s.state()
        (journal,) = tmp_path.rglob("*.dpapi")
        checkpoint = journal.read_bytes()
        op["trim"] = [250, 5, 40, 5]
        with pytest.raises(ValueError, match="clip"):
            edit(s, "crop_image", **op)
        assert s.state() == state and journal.read_bytes() == checkpoint
        edit(s, "undo")
        assert render(src, 0).tobytes() == render(s.doc.tobytes(), 0).tobytes()
        edit(s, "redo")
    with closing(Session(src)) as s:
        (entry,) = s.journal.scan()
        s.recover(entry["id"], Event())
        s.save(out, Event())
    assert original == src.read_bytes()
    verify(src, out, 90)


def test_hidden_and_cancelled_do_not_advance_history(tmp_path):
    src = tmp_path / "in.pdf"
    op = fixture(src, occluded=True)
    with closing(Session(src)) as s:
        state = s.state()
        with pytest.raises(ValueError, match="visible"):
            edit(s, "crop_image", **op)
        stop = Event()
        stop.set()
        with pytest.raises(InterruptedError):
            s.edit("crop_image", 0, stop, lambda *_: None, **op)
        assert s.state() == state and not list(tmp_path.rglob("*.dpapi"))


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_crop_box_uses_actual_rotated_user_units(tmp_path, rotation):
    from core.editing import images

    src, dst = tmp_path / "scaled.pdf", tmp_path / "output.pdf"
    opts = fixture(src, rotation)
    with pdf.open(src) as doc:
        doc.xref_set_key(doc[0].xref, "UserUnit", "2")
        doc.saveIncr()
    original = src.read_bytes()
    with closing(Session(src)) as session:
        (item,) = images(session.doc[0])
        bounds = item["placements"][1]["rect"]
        assert (
            bounds
            == {
                0: [420, 80, 660, 240],
                90: [240, 420, 400, 660],
                180: [60, 240, 300, 400],
                270: [80, 60, 240, 300],
            }[rotation]
        )
        edit(session, "crop_image", **opts)
        session.save(dst, Event())
    verify(src, dst, rotation)
    assert original == src.read_bytes()


@pytest.mark.parametrize("kind", ["crop_image", "image"])
@pytest.mark.parametrize("target", ["stream", "image"])
def test_preserve_image_and_content_stream_metadata(tmp_path, kind, target):
    from PIL import Image

    src, photo = tmp_path / "original.pdf", tmp_path / "blue.png"
    opts = fixture(src)
    with pdf.open(src) as doc:
        ref = doc.get_new_xref()
        doc.update_object(ref, "<< /Type /Metadata /Subtype /XML >>")
        doc.update_stream(ref, b"<sheet>Retain 3259</sheet>")
        item = opts["xref"] if target == "image" else doc[0].get_contents()[5]
        doc.xref_set_key(item, "Metadata", f"{ref} 0 R")
        doc.saveIncr()
    original = src.read_bytes()
    if kind == "image":
        Image.new("RGB", (12, 8), (37, 27, 158)).save(photo)
        opts.pop("trim")
        opts["path"] = str(photo)
    with closing(Session(src)) as session:
        state = session.state()
        with pytest.raises(ValueError, match="metadata"):
            edit(session, kind, **opts)
        assert session.state() == state and not session.past
    assert src.read_bytes() == original and not list(tmp_path.rglob("*.dpapi"))
