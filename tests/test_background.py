from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader

from apps.background import BackgroundDialog
from core.background import review
from core.engine import Session
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_text_choice import editor as editor
from tests.test_text_choice import wait
from tests.test_text_fidelity import pixels

OPTIONS = dict(first=0, last=2, color="#00FF00", opacity=50, remove=False)


def sample():
    with pdf.open() as doc:
        for i in range(3):
            page = doc.new_page(width=300, height=240)
            page.insert_text((60, 90), "Original")
            page.draw_rect((100, 100, 200, 140), fill=(1, 0, 0))
            page.insert_link(
                dict(kind=pdf.LINK_URI, uri="https://example.org/")
                | {"from": pdf.Rect(60, 70, 110, 95)}
            )
            if i == 1:
                page.set_cropbox(pdf.Rect(20, 20, 280, 220))
                page.set_rotation(90)
        return doc.tobytes()


def check(path, expected):
    reader = PdfReader(path, strict=True)
    with pdf.open(path) as doc:
        for i, page in enumerate(doc):
            assert "Original" in page.get_text()
            assert page.get_links()[0]["uri"] == "https://example.org/"
            assert "Original" in reader.pages[i].extract_text()
            native = page.get_pixmap()
            other = pixels(path.read_bytes(), i)
            for x, y in [
                (5, 5),
                (native.width - 5, native.height - 5),
                (native.width // 2, native.height // 2),
            ]:
                color = (
                    (255, 0, 0)
                    if x == native.width // 2
                    else expected
                    if i < 2
                    else (255, 255, 255)
                )
                assert native.pixel(x, y) == pytest.approx(color, abs=2)
                assert other.getpixel((2 * x, 2 * y)) == pytest.approx(color, abs=2)


def edit(session, kind="background", **options):
    session.edit(kind, 0, Event(), lambda *_: None, **options)


def test_roundtrip(tmp_path):
    src = tmp_path / "original.pdf"
    original = sample()
    src.write_bytes(original)
    with closing(Session(src)) as s:
        _, preview = review(s, 0, Event(), OPTIONS)
        assert preview.pixel(5, 5) == pytest.approx((128, 255, 128), abs=2)
        assert not s.journal.scan()
        edit(s, **OPTIONS)
    with closing(Session(src)) as s:
        s.recover(s.journal.scan()[0]["id"], Event())
        for step in ("recover", "undo", "redo"):
            if step != "recover":
                edit(s, step)
            out = tmp_path / (step + ".pdf")
            s.save(out, Event())
            check(out, (255, 255, 255) if step == "undo" else (128, 255, 128))
    with closing(Session(out)) as s:
        edit(s, **dict(OPTIONS, color="#0000ff"))
        replaced = tmp_path / "replaced.pdf"
        s.save(replaced, Event())
        check(replaced, (128, 128, 255))
    with closing(Session(replaced)) as s:
        with pytest.raises(ValueError, match="Page 3"):
            edit(s, **dict(OPTIONS, remove=True, last=3))
        assert not s.state()["dirty"]
        edit(s, **dict(OPTIONS, remove=True))
        clean = tmp_path / "clean.pdf"
        s.save(clean, Event())
        check(clean, (255, 255, 255))
        for i in range(3):
            assert pixels(original, i).tobytes() == pixels(clean.read_bytes(), i).tobytes()
    assert src.read_bytes() == original


@pytest.mark.parametrize(
    "bad",
    [
        dict(color="red"),
        dict(last=4),
        dict(first=1),
        dict(opacity=True),
        dict(opacity=101),
        dict(remove=1),
    ],
)
def test_invalid(tmp_path, bad):
    src = tmp_path / "original.pdf"
    src.write_bytes(sample())
    with closing(Session(src)) as s:
        with pytest.raises(ValueError):
            edit(s, **dict(OPTIONS, **bad))
        assert not s.state()["dirty"] and not s.journal.scan()


def test_dialog(tmp_path, app, editor):
    src = tmp_path / "original.pdf"
    src.write_bytes(sample())
    editor.open_file(src)
    wait(lambda: editor.ready)
    menu = editor.build_pages_menu()
    action = next(a for a in menu.actions() if a.text().startswith("Page background"))
    for cancel in (True, False):
        action.trigger()
        wait(lambda: isinstance(app.activeModalWidget(), BackgroundDialog))
        dlg = app.activeModalWidget()
        dlg.color.setText("#00FF00")
        dlg.opacity.setValue(50)
        dlg.preview.click()
        wait(lambda: not editor.busy)
        assert dlg.go.isEnabled(), dlg.status.text()
        dlg.last.setValue(2)
        assert not dlg.go.isEnabled()
        if cancel:
            dlg.reject()
            assert not editor.state["dirty"]
            continue
        dlg.preview.click()
        wait(lambda: not editor.busy)
        dlg.go.click()
        wait(lambda: editor.ready and editor.state["dirty"])
    out = tmp_path / "green.pdf"
    editor.save(out)
    wait(lambda: not editor.busy and out.exists())
    check(out, (128, 255, 128))


def test_cancel_mid_range(tmp_path):
    src = tmp_path / "original.pdf"
    src.write_bytes(sample())
    cancel = Event()
    with closing(Session(src)) as s:
        with pytest.raises(InterruptedError):
            s.edit("background", 0, cancel, lambda *_: cancel.set(), **OPTIONS)
        assert not s.state()["dirty"] and not s.journal.scan()
        assert s.doc[0].get_pixmap().pixel(5, 5) == (255, 255, 255)


def test_blend_and_repeat(tmp_path):
    src = tmp_path / "blend.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=100, height=100)
        page.draw_rect((25, 25, 75, 75), fill=(1, 0, 0), fill_opacity=0.5)
        doc.new_page(width=100, height=100)
        doc.save(src)
    with closing(Session(src)) as s:
        edit(s, **OPTIONS)
        edit(s, **OPTIONS)
        out = tmp_path / "blend-out.pdf"
        s.save(out, Event())
    with pdf.open(out) as doc:
        for i in range(2):
            expected = (192, 128, 64) if i == 0 else (128, 255, 128)
            assert doc[i].get_pixmap().pixel(50, 50) == pytest.approx(expected, abs=3)
            assert pixels(out.read_bytes(), i).getpixel((100, 100)) == pytest.approx(
                expected, abs=3
            )
    with closing(Session(out)) as s:
        edit(s, **dict(OPTIONS, remove=True))
        clean = tmp_path / "restored.pdf"
        s.save(clean, Event())
        assert pixels(clean.read_bytes(), 1).tobytes() == pixels(src.read_bytes(), 1).tobytes()


def test_modified_marker(tmp_path):
    src = tmp_path / "changed.pdf"
    with pdf.open(stream=sample()) as doc:
        from core.background import apply

        apply(doc, dict(OPTIONS, kind="background", page=0), Event())
        ref = doc[0].get_contents()[0]
        doc.update_stream(ref, doc.xref_stream(ref) + b"0 0 20 20 re f\n")
        doc.save(src)
    with closing(Session(src)) as s:
        with pytest.raises(ValueError, match="modified"):
            edit(s, **dict(OPTIONS, remove=True))
        assert not s.state()["dirty"]
