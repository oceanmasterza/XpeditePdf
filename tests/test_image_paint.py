"""Compare isolated image compositing with separately authored PDF instructions."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader

from apps.image_choice import ImageChoice
from apps.image_paint import ImagePaintDialog
from core.engine import Session
from core.image_paint import review
from tests.test_crop import TRANSFORMS, fixture, render
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_text_choice import editor as editor
from tests.test_text_choice import wait

BLUE = b"q 0 0 1 rg 0 0 360 240 re f Q"


def prepare(path, rotation=0, transform=TRANSFORMS[0], **kwargs):
    args = fixture(path, rotation, transform, prefix=BLUE, **kwargs)
    args.pop("trim")
    return args


def reference(tmp_path, rotation=0, transform=TRANSFORMS[0], state="/ca .5 /BM /Multiply"):
    ref = tmp_path / "ref.pdf"
    prepare(ref, rotation, transform, before=b"/Expected gs\n")
    out = tmp_path / "expected.pdf"
    with pdf.open(ref) as doc:
        resources = int(doc.xref_get_key(doc[0].xref, "Resources")[1].split()[0])
        doc.xref_set_key(resources, "ExtGState", f"<</Expected<<{state}>>>>")
        doc.save(out)
    return out


def verify(src, out, expected):
    for i, ref in enumerate((expected, src)):
        assert render(out, i).tobytes() == render(ref, i).tobytes()
        with pdf.open(out) as actual, pdf.open(ref) as original:
            assert actual[i].get_pixmap().samples == original[i].get_pixmap().samples
            assert actual[i].get_text() == original[i].get_text()

    def samples(path):
        objects = PdfReader(path, strict=True).pages[0]["/Resources"]["/XObject"]
        return [obj.get_object().get_data() for obj in objects.values()]

    assert samples(src) == samples(out)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("transform", TRANSFORMS[::2])
def test_paint(tmp_path, rotation, transform):
    src = tmp_path / "source.pdf"
    args = prepare(src, rotation, transform)
    args.update(opacity=50, blend="Multiply")
    original = src.read_bytes()
    expected = reference(tmp_path, rotation, transform)
    with closing(Session(src)) as s:
        _, preview = review(s, 0, Event(), args)
        assert preview.width and not s.journal.scan()
        s.edit("image_paint", 0, Event(), lambda *_: None, **args)
    with closing(Session(src)) as s:
        s.recover(s.journal.scan()[0]["id"], Event())
        for step in ("recover", "undo", "redo"):
            if step != "recover":
                s.edit(step, 0, Event(), lambda *_: None)
            out = tmp_path / (step + ".pdf")
            s.save(out, Event())
            verify(src, out, src if step == "undo" else expected)
    assert src.read_bytes() == original


@pytest.mark.parametrize(
    "bad",
    [
        {},
        dict(occurrence=3, opacity=10),
        dict(opacity=True),
        dict(opacity=101),
        dict(blend="Wrong"),
        dict(opacity=0),
        dict(opacity=100),
    ],
)
def test_refuse(tmp_path, bad):
    src = tmp_path / "source.pdf"
    args = prepare(src)
    with closing(Session(src)) as s:
        with pytest.raises(ValueError):
            s.edit("image_paint", 0, Event(), lambda *_: None, **(args | bad))
        assert not s.journal.scan() and not s.state()["dirty"]


def test_editor(tmp_path, app, editor):
    src = tmp_path / "source.pdf"
    prepare(src)
    editor.open_file(src)
    wait(lambda: editor.ready)
    editor.image_dialog()
    wait(lambda: isinstance(app.activeModalWidget(), ImageChoice))
    pick = app.activeModalWidget()
    pick.table.selectRow(1)
    pick.all_uses.click()
    assert not pick.paint.isEnabled()
    pick.single.click()
    pick.paint.click()
    wait(lambda: isinstance(app.activeModalWidget(), ImagePaintDialog))
    dlg = app.activeModalWidget()
    assert not dlg.preview.isEnabled()
    dlg.opacity.setValue(50)
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.blend.setCurrentIndex(dlg.blend.findData("Multiply"))
    assert not dlg.go.isEnabled()
    dlg.preview.click()
    wait(lambda: not editor.busy)
    assert dlg.go.isEnabled(), dlg.status.text()
    dlg.go.click()
    wait(lambda: editor.ready and editor.state["dirty"])
    out = tmp_path / "saved.pdf"
    editor.save(out)
    wait(lambda: not editor.busy and out.exists())
    verify(src, out, reference(tmp_path))


@pytest.mark.parametrize(
    "mode",
    "Normal Multiply Screen Overlay Darken Lighten ColorDodge ColorBurn HardLight SoftLight Difference Exclusion Hue Saturation Color Luminosity".split(),
)
def test_modes(tmp_path, mode):
    src = tmp_path / "source.pdf"
    args = prepare(src)
    with closing(Session(src)) as s:
        s.edit("image_paint", 0, Event(), lambda *_: None, **args, opacity=43, blend=mode)
        out = tmp_path / "out.pdf"
        s.save(out, Event())
    verify(src, out, reference(tmp_path, state=f"/ca .43 /BM /{mode}"))


@pytest.mark.parametrize("order", ["alpha", "blend"])
def test_inherit_after_reopen(tmp_path, order):
    src = tmp_path / "source.pdf"
    args = prepare(src)
    first, second = dict(opacity=50), dict(blend="Multiply")
    if order == "blend":
        first, second = second, first
    with closing(Session(src)) as s:
        s.edit("image_paint", 0, Event(), lambda *_: None, **args, **first)
        intermediate = tmp_path / "intermediate.pdf"
        s.save(intermediate, Event())
    with closing(Session(intermediate)) as s:
        args["xref"] = s.doc[0].get_images()[0][0]
        s.edit("image_paint", 0, Event(), lambda *_: None, **args, **second)
        out = tmp_path / "out.pdf"
        s.save(out, Event())
    verify(src, out, reference(tmp_path))


def test_crop_then_paint(tmp_path):
    src = tmp_path / "source.pdf"
    args = prepare(src)
    with closing(Session(src)) as s:
        s.edit("crop_image", 0, Event(), lambda *_: None, **args, trim=[250, 0, 0, 0])
        s.edit("image_paint", 0, Event(), lambda *_: None, **args, opacity=50)
        out = tmp_path / "out.pdf"
        s.save(out, Event())
    rendered = render(out, 0)
    assert rendered.getpixel((440, 150)) == (0, 0, 255)
    assert rendered.getpixel((520, 150)) == render(reference(tmp_path, state="/ca .5"), 0).getpixel(
        (520, 150)
    )
    assert render(out, 1).tobytes() == render(src, 1).tobytes()


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("alpha", [1, 24, 49])
def test_faint_reopens_for_crop(tmp_path, rotation, alpha):
    from core.editing import images

    src = tmp_path / "source.pdf"
    args = prepare(src, rotation)
    faint = tmp_path / "faint.pdf"
    with closing(Session(src)) as s:
        s.edit("image_paint", 0, Event(), lambda *_: None, **args, opacity=alpha)
        s.save(faint, Event())
    verify(src, faint, reference(tmp_path, rotation, state=f"/ca {alpha / 100}"))
    with closing(Session(faint)) as s:
        (row,) = images(s.doc[0], Event())
        assert len(row["placements"]) == 2
        args["xref"] = row["xref"]
        s.edit("crop_image", 0, Event(), lambda *_: None, **args, trim=[250, 0, 0, 0])
        s.edit("image_paint", 0, Event(), lambda *_: None, **args, opacity=80)
        out = tmp_path / "cropped.pdf"
        s.save(out, Event())
        assert render(out, 1).tobytes() == render(src, 1).tobytes()
        assert render(out, 0).tobytes() != render(faint, 0).tobytes()
