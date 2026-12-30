"""WebP frame, transparency, page order and visible appearance across both applications."""

from contextlib import closing

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox

from apps.window import Window
from tests.test_create_choice import active, destination, wait
from tests.test_creation_reference import image_object, roundtrip
from tests.test_docx_choice import app as app
from tests.test_docx_choice import owner as owner
from tests.test_tiff_choice import editor as editor
from tests.test_tiff_choice import images


def sample(path, *, lossless=True, orientation=1, dpi=None):
    with Image.new("RGBA", (320, 144), (28, 64, 98, 255)) as picture:
        draw = ImageDraw.Draw(picture)
        draw.rectangle((0, 0, 79, 64), fill=(211, 37, 76, 128))
        draw.rectangle((104, 81, 198, 133), fill=(26, 103, 70, 0))
        draw.rectangle((219, 0, 319, 68), fill=(123, 66, 43, 244))
        exif = Image.Exif()
        exif[274] = orientation
        if dpi:
            exif[282], exif[283], exif[296] = *dpi, 2
        picture.save(path, lossless=lossless, exif=exif, exact=True)
    return path


@pytest.mark.parametrize("lossless", [True, False])
def test_alpha_and_all_rotations_across_readers(tmp_path, lossless):
    files = [
        (sample(tmp_path / f"Plan {n}.webp", lossless=lossless, orientation=n), 96)
        for n in range(1, 9)
    ]
    files.append(
        (sample(tmp_path / "Wide.WEBP", lossless=lossless, orientation=6, dpi=(144, 72)), (72, 144))
    )
    with closing(roundtrip(tmp_path / "All.pdf", files)) as reader:
        for page in reader.pages:
            obj = image_object(page)
            assert obj["/ColorSpace"] == "/DeviceRGB"
            assert "/Metadata" not in obj and "/SMask" in obj


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WebP", "TXT", "JSON", "TIFF"])
@pytest.mark.parametrize("step", ["format", "picker"])
def test_changed_image_target_never_creates_file(owner, monkeypatch, fmt, step):
    notices = []
    owner.notify = notices.append
    owner.job = lambda *_args, **_opts: pytest.fail("Unexpected submission")
    owner.page_range = lambda: dict(first=1, last=2)

    def select(*_):
        if step == "format":
            owner.state["revision"] += 1
        return fmt, True

    def path(*_):
        assert step == "picker"
        owner.index -= 1
        return "Moved." + fmt.lower()

    monkeypatch.setattr(QInputDialog, "getItem", select)
    owner.output_path = path
    Window.export_dialog(owner)
    assert notices == ["The document changed. Choose the pages again."]


def test_editor_create_and_export_current_revision(editor, tmp_path, monkeypatch):
    output = tmp_path / "Combined.pdf"
    target = tmp_path / "Turned.webp"
    panel = sample(tmp_path / "Panel.webp")
    blue = tmp_path / "Other.png"
    Image.new("RGB", (320, 144), "blue").save(blue)
    sources = {path: path.read_bytes() for path in [blue, panel]}

    def select(_parent, _title, _folder, formats):
        assert "*.webp" in formats
        return list(map(str, sources)), ""

    monkeypatch.setattr(QFileDialog, "getOpenFileNames", select)
    destination(monkeypatch, output)
    dialog = images(editor)
    dialog.images.add.click()
    assert dialog.go.isEnabled()
    dialog.go.click()
    wait(lambda: not editor.busy)
    assert output.exists(), editor.note.text()
    active(QMessageBox).button(QMessageBox.StandardButton.Close).click()
    original = output.read_bytes()
    with pdfium.PdfDocument(output) as result:
        assert len(result) == 2
        with closing(result[1]) as sheet:
            assert sheet.get_size() == (240, 108)
    editor.open_file(output)
    wait(lambda: editor.ready and not editor.busy)
    editor.goto(1)
    wait(lambda: editor.ready and editor.index == 1)
    editor.rotate.click()
    wait(lambda: editor.ready and editor.state["revision"] == 1)
    calls = []

    def pick(_parent, _title, suggested, formats, **kwargs):
        calls.append((suggested, formats))
        return str(target), formats

    def choose():
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, QInputDialog):
            if "WebP" in dialog.comboBoxItems() and "lossless WebP" in dialog.labelText():
                dialog.setTextValue("WebP")
                dialog.accept()
                return
        if dialog:
            dialog.reject()

    monkeypatch.setattr(QFileDialog, "getSaveFileName", pick)
    QTimer.singleShot(5, choose)
    editor.export_dialog()
    assert calls == [(str(tmp_path / "Combined - export.webp"), "WEBP (*.webp)")]
    wait(lambda: not editor.busy)
    assert target.exists(), editor.note.text()
    with pdf.open(output) as reference, Image.open(target) as actual:
        page = reference[1]
        page.set_rotation(90)
        pix = page.get_pixmap(matrix=pdf.Matrix(2, 2))
        assert actual.size == (216, 480) and actual.format == "WEBP" and actual.n_frames == 1
        assert actual.convert("RGB").tobytes() == pix.samples
    assert editor.index == 1 and editor.state["dirty"]
    assert output.read_bytes() == original
    assert all(path.read_bytes() == data for path, data in sources.items())


@pytest.mark.parametrize("lossless", [True, False])
@pytest.mark.parametrize("single", [True, False])
def test_alpha_rgb_separate_after_recovery_and_replacement(tmp_path, lossless, single):
    from threading import Event

    from PIL import ImageOps
    from pypdf import PdfReader

    from core.engine import Session
    from tests.test_image_choice import shared
    from tests.test_mark_review import change

    original = shared(tmp_path / "Source.pdf")
    before = original.read_bytes()
    webp = sample(tmp_path / "Red.webp", lossless=lossless, orientation=8)
    with Image.open(webp) as im, ImageOps.exif_transpose(im) as oriented:
        rgb = oriented.convert("RGB").tobytes()
        mask = oriented.getchannel("A").tobytes()
    with closing(Session(original)) as s:
        xref = s.doc[0].get_images()[0][0]
        options = dict(occurrence=1) if single else {}
        change(s, "image", 0, xref=xref, path=str(webp), **options)
        assert s.past[-1]["webp"] is True
        # The imported image is not needed again on undo, replay or recovery.
        webp.unlink()
        change(s, "undo", 0)
        change(s, "redo", 0)
    copy = tmp_path / "Reviewed.pdf"
    with closing(Session(original)) as s:
        (entry,) = s.journal.scan()
        assert s.recover(entry["id"], Event())["dirty"]
        s.save(copy, Event())
    with closing(PdfReader(copy, strict=True)) as reader:
        objects = [
            page["/Resources"]["/XObject"][args[0]]
            for page in reader.pages
            for args, op in page.get_contents().operations
            if op == b"Do"
        ]
        assert len(objects) == 3
        for i, image in enumerate(objects):
            if not single or i == 1:
                assert image["/ColorSpace"] == "/DeviceRGB"
                assert image["/Width"] == 144 and image["/Height"] == 320
                assert image.get_data() == rgb and image["/SMask"].get_data() == mask
            else:
                assert "/SMask" not in image and image["/Width"] == 120
    assert before == original.read_bytes()


def test_advisory_bit_does_not_hide_alpha_in_saved_pdf(tmp_path):
    from tests.test_creation_reference import publish

    path = tmp_path / "Advice.webp"
    Image.new("RGBA", (120, 80), (44, 55, 66, 70)).save(path, lossless=True)
    data = bytearray(path.read_bytes())
    assert data[12:16] == b"VP8L" and data[24] & 16
    data[24] &= ~16
    path.write_bytes(data)
    with closing(publish(tmp_path / "Result.pdf", 1, images=[str(path)])) as reader:
        image = image_object(reader.pages[0])
        assert image["/SMask"].get_data() == bytes([70]) * 120 * 80
        assert image.get_data() == bytes([44, 55, 66]) * 120 * 80
    assert path.read_bytes() == data
