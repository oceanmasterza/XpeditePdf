from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader

from apps.vectors import VectorDialog
from core.engine import Session
from core.vectors import review
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_text_choice import editor as editor
from tests.test_text_choice import wait
from tests.test_text_fidelity import pixels
from tests.test_vectors import change, edit


def scene(extra=""):
    with pdf.open() as doc:
        page = doc.new_page(width=300, height=150)
        ref = doc.get_new_xref()
        doc.update_object(ref, "<<>>")
        doc.update_stream(
            ref,
            b"0 0 1 rg 0 0 150 150 re f /Prior gs 50 20 150 100 re 1 0 0 rg f 220 20 50 100 re f",
        )
        page.set_contents(ref)
        resources = doc.get_new_xref()
        doc.update_object(resources, "<</ExtGState<</Prior<</ca .75 /CA .5 " + extra + ">>>>>>")
        for pg in (0, 1):
            if pg:
                doc.new_page(width=300, height=150).set_contents(ref)
            doc.xref_set_key(doc[pg].xref, "Resources", f"{resources} 0 R")
        return doc.tobytes()


def check(path, expected):
    reader = PdfReader(path, strict=True)
    assert list(reader.pages[1]["/Resources"]["/ExtGState"]) == ["/Prior"]
    with pdf.open(path) as doc:
        for index, page in enumerate(doc):
            native = page.get_pixmap()
            other = pixels(path.read_bytes(), index)
            for x, color in [
                (20, (0, 0, 255)),
                (100, expected if not index else (191, 0, 64)),
                (240, (255, 64, 64)),
            ]:
                assert native.pixel(x, 70) == pytest.approx(color, abs=3)
                assert other.getpixel((2 * x, 140)) == pytest.approx(color, abs=3)


@pytest.mark.parametrize(
    "options,expected",
    [
        (dict(opacity=50), (128, 0, 128)),
        (dict(blend="Multiply"), (0, 0, 64)),
        (dict(blend="Screen"), (191, 0, 255)),
        (dict(opacity=50, blend="Multiply"), (0, 0, 128)),
    ],
)
def test_saved_paint(tmp_path, options, expected):
    src = tmp_path / "source.pdf"
    original = scene()
    src.write_bytes(original)
    with closing(Session(src)) as s:
        args = change(s, **options)
        _, preview = review(s, 0, Event(), args)
        assert preview.pixel(300, 210) == pytest.approx(expected, abs=3)
        assert not s.journal.scan()
        edit(s, **args)
    with closing(Session(src)) as s:
        s.recover(s.journal.scan()[0]["id"], Event())
        for step in ("recover", "undo", "redo"):
            if step != "recover":
                edit(s, step)
            out = tmp_path / (step + ".pdf")
            s.save(out, Event())
            check(out, (191, 0, 64) if step == "undo" else expected)
    assert src.read_bytes() == original


@pytest.mark.parametrize(
    "bad",
    [
        dict(opacity=0),
        dict(opacity=True),
        dict(blend="Other"),
        dict(blend="Screen", dx=1),
        dict(opacity=50, remove=True),
    ],
)
def test_bad(tmp_path, bad):
    src = tmp_path / "source.pdf"
    src.write_bytes(scene())
    with closing(Session(src)) as s:
        with pytest.raises(ValueError):
            edit(s, **change(s, **bad))
        assert not s.state()["dirty"]


def test_mask(tmp_path):
    src = tmp_path / "source.pdf"
    src.write_bytes(scene("/SMask /None"))
    with closing(Session(src)) as s, pytest.raises(ValueError, match="graphics states"):
        review(s, 0, Event())


def test_dialog(tmp_path, app, editor):
    src = tmp_path / "source.pdf"
    src.write_bytes(scene())
    editor.open_file(src)
    wait(lambda: editor.ready)
    menu = editor.build_pages_menu()
    next(a for a in menu.actions() if a.text().startswith("Edit vector path")).trigger()
    wait(lambda: isinstance(app.activeModalWidget(), VectorDialog))
    dlg = app.activeModalWidget()
    dlg.path.setCurrentRow(1)
    dlg.opacity.setValue(50)
    assert not dlg.remove.isEnabled()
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
    check(out, (0, 0, 128))


@pytest.mark.parametrize(
    "mode",
    "Normal Multiply Screen Overlay Darken Lighten ColorDodge ColorBurn HardLight SoftLight Difference Exclusion Hue Saturation Color Luminosity".split(),
)
def test_reference_modes(tmp_path, mode):
    src = tmp_path / "source.pdf"
    src.write_bytes(scene())
    with closing(Session(src)) as s:
        edit(s, **change(s, opacity=42, blend=mode))
        out = tmp_path / "out.pdf"
        s.save(out, Event())
    with pdf.open(stream=scene()) as ref:
        pg = ref[0]
        resources = int(ref.xref_get_key(pg.xref, "Resources")[1].split()[0])
        ref.xref_set_key(resources, "ExtGState/Test", f"<</ca .42 /BM /{mode}>>")
        stream = pg.get_contents()[0]
        ref.update_stream(
            stream,
            b"0 0 1 rg 0 0 150 150 re f q /Test gs 1 0 0 rg 50 20 150 100 re f Q /Prior gs 1 0 0 rg 220 20 50 100 re f",
        )
        expected = ref.tobytes()
    assert pixels(out.read_bytes(), 0).tobytes() == pixels(expected, 0).tobytes()


def test_stroke_and_reopen(tmp_path):
    src = tmp_path / "stroke.pdf"
    with pdf.open() as d:
        p = d.new_page(width=200, height=100)
        p.draw_line((10, 50), (190, 50), color=(0, 0, 0), width=8, stroke_opacity=0.25)
        d.save(src)
    for opacity in (67, 90, 67):
        with closing(Session(src)) as s:
            edit(s, **change(s, 0, opacity=opacity))
            src = tmp_path / (src.stem + "a.pdf")
            s.save(src, Event())
            assert pixels(src.read_bytes(), 0).getpixel((100, 100)) == pytest.approx(
                (255 * (1 - opacity / 100),) * 3, abs=2
            )


def test_background_protected(tmp_path):
    src = tmp_path / "background.pdf"
    src.write_bytes(scene())
    with closing(Session(src)) as s:
        edit(s, "background", first=0, last=1, color="#00FF00", opacity=70, remove=False)
        with pytest.raises(ValueError, match="Page background"):
            edit(s, **change(s, 0, opacity=50))
        edit(s, **change(s, 2, opacity=50))
        edit(s, "background", first=0, last=1, color="#00FF00", opacity=70, remove=True)
        out = tmp_path / "saved.pdf"
        s.save(out, Event())
        check(out, (128, 0, 128))
