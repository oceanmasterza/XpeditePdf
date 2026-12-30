import json
from threading import Event

import pypdfium2 as pdfium
import pytest
from PIL import Image
from pypdf import PdfReader

from core.export import execute


def edit(doc, kind, **args):
    return doc.edit(kind, 1, Event(), lambda *_: None, **args)


def test_text_image_and_original(session, source, tmp_path):
    original = source.read_bytes()
    words = session.render(1, 1)[0]["words"]
    rect = next(w[:4] for w in words if w[4] == "library")
    edit(session, "replace", value="school", rects=[rect])
    assert "library" not in session.doc[1].get_text()
    edit(session, "undo")
    assert "library" in session.doc[1].get_text()
    edit(session, "redo")
    image = tmp_path / "blue.png"
    Image.new("RGB", (100, 80), "blue").save(image)
    xref = session.doc[1].get_images()[0][0]
    edit(session, "image", xref=xref, path=str(image))
    image.unlink()
    edit(session, "undo")
    edit(session, "redo")
    path = tmp_path / "updated.pdf"
    session.save(path, Event())
    out = PdfReader(path, strict=True)
    page = out.pages[1]
    text = page.extract_text()
    assert "school" in text and "library" not in text and "invoice" in text
    with pdfium.PdfDocument(path) as doc, pdfium.PdfDocument(source) as before:

        def raster(doc, index):
            return doc[index].render().to_pil().convert("RGB")

        assert raster(doc, 1).getpixel((130, 320)) == (0, 0, 255)
        assert raster(before, 1).getpixel((130, 320)) == (0, 128, 0)
        for index in (0, 2):
            assert raster(doc, index).tobytes() == raster(before, index).tobytes()
        diff_area = (0, 180, 610, 230)
        assert (
            raster(doc, 1).crop(diff_area).tobytes() == raster(before, 1).crop(diff_area).tobytes()
        )
    assert source.read_bytes() == original


@pytest.mark.parametrize("fmt", ["pdf", "png", "jpeg", "txt", "json"])
def test_export(session, tmp_path, fmt):
    path = tmp_path / ("export." + fmt)

    def run():
        execute("export", session, Event(), lambda *_: None, first=1, last=2, fmt=fmt, path=path)

    run()
    if fmt == "pdf":
        out = PdfReader(path, strict=True)
        assert len(out.pages) == 1 and "report 2" in out.pages[0].extract_text()
    elif fmt in ("jpeg", "png"):
        with Image.open(path) as image:
            assert image.size == (1224, 1584)
            assert image.getpixel((260, 640))[1] > 100
    elif fmt == "txt":
        assert "report 2" in path.read_text() and "report 3" not in path.read_text()
    else:
        assert json.loads(path.read_text())[0]["page"] == 2
    with pytest.raises(FileExistsError):
        run()


def test_merge_and_split(session, source, tmp_path):
    edit(session, "append", path=str(source))
    assert len(session.doc) == 6
    edit(session, "undo")
    assert len(session.doc) == 3
    edit(session, "redo")
    path = tmp_path / "split.pdf"
    execute("export", session, Event(), lambda *_: None, first=2, last=5, fmt="pdf", path=path)
    out = PdfReader(path, strict=True)
    assert len(out.pages) == 3
    assert all(f"report {n}" in page.extract_text() for n, page in zip([3, 1, 2], out.pages))


def test_constrained_replacement_rollback(session):
    words = session.render(1, 1)[0]["words"]
    rect = next(w[:4] for w in words if w[4] == "library")
    for text in ("text" * 100, "一", "bad\ntext"):
        with pytest.raises(ValueError):
            edit(session, "replace", rects=[rect], value=text)
    assert not session.state()["dirty"]
    assert "library" in session.doc[1].get_text()


def test_repeated_image_replacement_only_lists_real_objects(session, tmp_path):
    from core.editing import images

    old = images(session.doc[1])
    assert len(old) == 1
    xref = old[0]["xref"]
    for colour in ("red", "blue", "red"):
        path = tmp_path / (colour + ".png")
        Image.new("RGB", (80, 80), colour).save(path)
        edit(session, "image", xref=xref, path=str(path))
        assert [item["xref"] for item in images(session.doc[1])] == [xref]
        assert len(session.doc[1].get_images()) == 1
        assert session.doc[1].get_pixmap().pixel(130, 320) == Image.new(
            "RGB", (1, 1), colour
        ).getpixel((0, 0))
