"""Creation must preserve inputs, current documents and competing output files."""

import json
import os
import struct
import zlib
from contextlib import closing
from io import BytesIO
from pathlib import Path
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import Image
from pypdf import PdfReader

from core.creation import create
from core.editing import images
from core.engine import Session
from core.worker import DocumentWorker

BLANK = dict(width=612, height=792, count=3)


def encoded(fmt="PNG", mode="RGB", color="red", **opts):
    data = BytesIO()
    with Image.new(mode, (72, 48), color) as image:
        image.save(data, format=fmt, **opts)
    return data.getvalue()


def scan(path, **opts):
    path.write_bytes(encoded(**opts))
    return str(path)


def produce(output, progress=lambda *_: None, **options):
    return create(str(output), Event(), progress, **options)


def clean(path):
    assert not path.exists() and not list(path.parent.glob(".pdf-work-*"))


def png(width, height, bits):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    # The oversized header test deliberately has no image payload to allocate.
    header = struct.pack(">IIBBBBB", width, height, bits, 2, 0, 0, 0)
    raw = bytes((1 + width * 6) * height) if bits == 16 else b""
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


@pytest.mark.parametrize(
    ("field", "values"),
    [
        ("count", [0, -1, 1001, 1.0, True, "2", None]),
        ("height", [9.9999, 14400.01, float("nan"), float("inf"), -float("inf")]),
        ("width", [0, 10**400, True, None, [], "612"]),
    ],
)
def test_invalid_blank_fields_leave_no_output(tmp_path, field, values):
    out = tmp_path / "unused.pdf"
    for value in values:
        with pytest.raises(ValueError):
            produce(out, blank={**BLANK, field: value})
        clean(out)


def test_invalid_modes_and_paths(tmp_path):
    path = scan(tmp_path / "valid.png")
    out = tmp_path / "new.pdf"
    for options in [
        {},
        dict(images=[path], blank=BLANK),
        dict(images=[], blank=BLANK),
        dict(blank={}),
        dict(blank=dict(width=612, height=792)),
        dict(blank=[]),
        dict(images=[]),
        dict(images=path),
        dict(images=[path] * 1001),
        dict(images=[None]),
    ]:
        with pytest.raises(ValueError):
            produce(out, **options)
        clean(out)
    for name in ("no-extension", "wrong.pdf.txt"):
        with pytest.raises(ValueError):
            produce(tmp_path / name, blank=BLANK)
        clean(tmp_path / name)
    with pytest.raises((ValueError, OSError)):
        produce(out, images=[path, str(tmp_path / "absent.png")])
    clean(out)


def test_maximum_blank_count_and_dimension_extremes(tmp_path):
    output = tmp_path / "新しい 文書.PDF"
    calls = []
    result = produce(
        output,
        lambda n, total: calls.append((n, total)),
        blank=dict(width=10.0, height=14400, count=1000),
    )
    assert result == dict(path=str(output), count=1000)
    assert calls[0] == (0, 1000) and calls[-1] == (1000, 1000)
    assert calls == sorted(calls) and all(total == 1000 for _, total in calls)
    with pdfium.PdfDocument(output) as doc:
        assert len(doc) == 1000
        for index in (0, 499, 999):
            assert doc[index].get_size() == pytest.approx((10, 14400))
            assert not list(doc[index].get_objects())


def invalid_image(kind):
    if kind in {"APNG", "MPO", "TIFF"}:
        with Image.new("RGB", (72, 48), "blue") as other:
            return encoded("PNG" if kind == "APNG" else kind, save_all=True, append_images=[other])
    if kind == "CMYK":
        return encoded("JPEG", "CMYK", (1, 30, 20, 0))
    if kind == "rgb-16":
        return png(72, 48, 16)
    if kind == "gray-16":
        return encoded("PNG", "I;16", 12345)
    if kind.startswith("orientation-"):
        exif = Image.Exif()
        exif[274] = 0 if kind.endswith("0") else 9
        return encoded("JPEG" if kind.endswith("0") else "PNG", exif=exif)
    if kind == "jpeg-truncated":
        return encoded("JPEG")[:-2]
    if kind in {"double-png", "double-jpeg"}:
        fmt = "PNG" if kind == "double-png" else "JPEG"
        return encoded(fmt) + encoded(fmt, color="blue")
    if kind == "bad-crc":
        data = bytearray(encoded())
        data[-13] ^= 1  # Last byte of the IDAT checksum.
        return bytes(data)
    if kind == "png-truncated":
        return encoded()[:-12]
    if kind == "short-iend":
        return encoded()[:-1]
    if kind == "empty":
        return b""
    assert kind == "disguised"
    return encoded("BMP")


@pytest.mark.parametrize(
    "kind",
    [
        "APNG",
        "MPO",
        "TIFF",
        "CMYK",
        "rgb-16",
        "gray-16",
        "orientation-0",
        "orientation-9",
        "jpeg-truncated",
        "double-jpeg",
        "double-png",
        "png-truncated",
        "short-iend",
        "bad-crc",
        "empty",
        "disguised",
    ],
)
def test_invalid_second_image_discards_the_whole_pdf(tmp_path, kind):
    first = tmp_path / "first.png"
    second = tmp_path / "second.jpg"
    out = tmp_path / "created.pdf"
    first.write_bytes(encoded())
    second.write_bytes(invalid_image(kind))
    originals = first.read_bytes(), second.read_bytes()
    with pytest.raises(ValueError):
        produce(out, images=[str(first), str(second)])
    clean(out)
    assert (first.read_bytes(), second.read_bytes()) == originals
    assert set(tmp_path.iterdir()) == {first, second}


def test_progressive_jpeg_with_end_marker_inside_comment(tmp_path):
    source, output = tmp_path / "thumbnail.jpg", tmp_path / "created.pdf"
    red = encoded("JPEG", progressive=True)
    # A length-prefixed JPEG comment can contain marker-like bytes.
    payload = b"embedded data " + encoded("JPEG", color="blue")
    comment = b"\xff\xfe" + struct.pack(">H", len(payload) + 2) + payload
    original = red[:2] + comment + red[2:]
    source.write_bytes(original)
    assert produce(output, images=[str(source)]) == dict(path=str(output), count=1)
    with pdfium.PdfDocument(output) as doc:
        pixels = doc[0].render().to_pil().convert("RGB")
        assert pixels.getpixel((5, 5))[0] >= 250
    assert source.read_bytes() == original


def test_size_limits_apply_before_image_decode(tmp_path, monkeypatch):
    out = tmp_path / "oversize.pdf"
    path = tmp_path / "header.png"
    path.write_bytes(png(10_001, 5000, 8))
    with pytest.raises(ValueError, match="50|megapixel"):
        produce(out, images=[str(path)])
    clean(out)

    def unexpected_decode(*args, **kwargs):
        pytest.fail("Compressed input limit must be checked first.")

    monkeypatch.setattr(Image, "open", unexpected_decode)
    for length, count, message in [(64 * 1024**2 + 1, 1, "64"), (64 * 1024**2, 9, "512")]:
        with path.open("wb") as data:
            data.truncate(length)
        with pytest.raises(ValueError, match=message):
            produce(out, images=[str(path)] * count)
        assert path.stat().st_size == length
        clean(out)


@pytest.mark.parametrize("mode", ["images", "blank"])
@pytest.mark.parametrize("when", ["preflight", 0, 1, 3])
def test_cancellation_at_start_midpoint_and_last_progress(tmp_path, mode, when):
    source = tmp_path / "source.jpg"
    original = encoded("JPEG")
    source.write_bytes(original)
    out = tmp_path / "unused.pdf"
    options = dict(images=[str(source)] * 3) if mode == "images" else dict(blank=BLANK)
    cancel = Event()
    if when == "preflight":
        cancel.set()

    def progress(done, total):
        assert total == 3 and not out.exists()
        if done == when:
            cancel.set()

    with pytest.raises(InterruptedError):
        create(str(out), cancel, progress, **options)
    assert cancel.is_set() and source.read_bytes() == original
    clean(out)


def test_repeated_input_uses_a_frozen_order_and_content_signature(tmp_path):
    out = tmp_path / "repeated.pdf"
    red = scan(tmp_path / "red.jpg")  # PNG bytes, despite the extension.
    blue = scan(tmp_path / "blue", fmt="JPEG", color="blue")
    files = [red, blue, red]
    originals = [Path(path).read_bytes() for path in files]

    def progress(done, total):
        assert total == 3 and not out.exists()
        if done == 0:
            files[:] = [blue]

    assert produce(out, progress, images=files) == dict(path=str(out), count=3)
    with pdfium.PdfDocument(out) as doc:
        assert len(doc) == 3
        frames = [p.render().to_pil().convert("RGB") for p in doc]
        assert frames[0].tobytes() == frames[2].tobytes()
        assert frames[0].getpixel((5, 5))[0] >= 250
        assert frames[1].getpixel((5, 5))[2] >= 250
    assert [Path(p).read_bytes() for p in [red, blue, red]] == originals


def test_repeated_pages_support_isolated_placement_and_rotation_edits(tmp_path):
    path, edited = tmp_path / "repeats.pdf", tmp_path / "changed.pdf"
    red = scan(tmp_path / "a.png")
    blue = scan(tmp_path / "b.png", color="blue")
    produce(path, images=[red] * 3)
    original = path.read_bytes()
    reader = PdfReader(path, strict=True)
    assert len({p.indirect_reference.idnum for p in reader.pages}) == 3
    with closing(Session(path)) as session:
        assert not session.reason
        [entry] = images(session.doc[1])
        [placement] = entry["placements"]
        session.edit(
            "image",
            1,
            Event(),
            lambda *_: None,
            xref=entry["xref"],
            occurrence=placement["occurrence"],
            path=blue,
        )
        session.edit("rotate", 1, Event(), lambda *_: None, angle=90)
        session.save(edited, Event())
    assert [p.rotation for p in PdfReader(edited, strict=True).pages] == [0, 90, 0]
    with pdfium.PdfDocument(edited) as doc:
        colors = [p.render().to_pil().convert("RGB").getpixel((5, 5)) for p in doc]
    assert colors == [(255, 0, 0), (0, 0, 255), (255, 0, 0)]
    assert path.read_bytes() == original


@pytest.mark.parametrize("when", [0, 1, 2])
def test_input_replaced_under_same_size_and_timestamp_is_detected(tmp_path, when):
    source, swapped = tmp_path / "one.png", tmp_path / "swapped.png"
    out = tmp_path / "unsafe.pdf"
    original = encoded()
    source.write_bytes(original)
    swapped.write_bytes(original)
    initial = source.stat()
    os.utime(swapped, ns=(initial.st_atime_ns, initial.st_mtime_ns))
    assert swapped.stat().st_ino != initial.st_ino

    def progress(done, total):
        if done == when:
            swapped.replace(source)

    with pytest.raises((ValueError, RuntimeError)):
        produce(out, progress, images=[str(source)] * 2)
    assert source.read_bytes() == original and source.stat().st_ino != initial.st_ino
    clean(out)


@pytest.mark.parametrize("when", [0, 1, 2])
def test_repeated_input_cannot_mix_changes_with_restored_timestamps(tmp_path, when):
    path = tmp_path / "recurring.png"
    out = tmp_path / "inconsistent.pdf"
    red, blue = encoded(), encoded(color="blue")
    assert len(red) == len(blue) and red != blue
    path.write_bytes(red)
    original = path.stat()

    def progress(done, total):
        if done == when:
            path.write_bytes(blue)
            os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
            changed = path.stat()
            assert changed.st_ino == original.st_ino
            assert changed.st_mtime_ns == original.st_mtime_ns

    with pytest.raises((ValueError, RuntimeError)):
        produce(out, progress, images=[str(path)] * 2)
    assert path.read_bytes() == blue
    clean(out)


def test_new_output_never_overwrites_a_hardlink_or_racing_writer(tmp_path):
    source = tmp_path / "picture.png"
    scan(source)
    original = source.read_bytes()
    alias = tmp_path / "linked.pdf"
    alias.hardlink_to(source)
    with pytest.raises(FileExistsError):
        produce(alias, images=[str(source)])
    out = tmp_path / "raced.pdf"

    def compete(done, total):
        if done == total:
            with out.open("xb") as f:
                f.write(b"competing copy")

    with pytest.raises(FileExistsError):
        produce(out, compete, images=[str(source)])
    assert out.read_bytes() == b"competing copy"
    assert source.read_bytes() == alias.read_bytes() == original
    assert set(tmp_path.iterdir()) == {source, alias, out}


def test_storage_failure_after_staging_leaves_no_partial_pdf(tmp_path, monkeypatch):
    out = tmp_path / "failed.pdf"

    def full(fd):
        raise OSError("No space available")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(OSError, match="No space"):
        produce(out, blank=BLANK)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("fault", ["cancel", "count", "dimensions", "content", "annotation"])
def test_interruption_or_wrong_document_after_write_is_not_published(tmp_path, monkeypatch, fault):
    target = tmp_path / "bad.pdf"
    cancel = Event()
    save = pdf.Document.save
    calls = []

    def inject(document, path, *args, **kwargs):
        save(document, path, *args, **kwargs)
        staged = Path(path)
        calls.append(staged)
        assert staged != target and not target.exists()
        if fault == "cancel":
            cancel.set()
        else:
            with pdf.open() as altered:
                for _ in range(1 if fault == "count" else 3):
                    altered.new_page(width=612, height=840 if fault == "dimensions" else 792)
                if fault == "content":
                    altered[1].insert_text((45, 90), "Unexpected text on a blank sheet")
                if fault == "annotation":
                    altered[1].add_text_annot((45, 90), "Unexpected note")
                data = BytesIO()
                save(altered, data)
                staged.write_bytes(data.getvalue())

    monkeypatch.setattr(pdf.Document, "save", inject)
    with pytest.raises(InterruptedError if fault == "cancel" else ValueError):
        create(str(target), cancel, lambda *_: None, blank=BLANK)
    assert len(calls) == 1 and not list(tmp_path.iterdir())


def test_reordered_staged_images_with_correct_sizes_cannot_be_published(tmp_path, monkeypatch):
    target = tmp_path / "bad-order.pdf"
    red, blue = tmp_path / "first.png", tmp_path / "second.png"
    scan(red)
    scan(blue, color="blue")
    source_bytes = red.read_bytes(), blue.read_bytes()
    save = pdf.Document.save
    calls = []

    def reverse(document, path, *args, **kwargs):
        save(document, path, *args, **kwargs)
        if not isinstance(path, (str, Path)):
            return
        staged = Path(path)
        assert staged != target and not target.exists()
        calls.append(staged)
        with pdf.open(staged) as altered:
            assert len(altered) == 2 and altered[0].rect == altered[1].rect
            altered.select([1, 0])
            data = BytesIO()
            save(altered, data)
        staged.write_bytes(data.getvalue())
        with pdfium.PdfDocument(staged) as check:
            colors = [p.render().to_pil().convert("RGB").getpixel((5, 5)) for p in check]
            assert colors == [(0, 0, 255), (255, 0, 0)]

    monkeypatch.setattr(pdf.Document, "save", reverse)
    with pytest.raises(ValueError):
        produce(target, images=[str(red), str(blue)])
    assert len(calls) == 1 and (red.read_bytes(), blue.read_bytes()) == source_bytes
    assert set(tmp_path.iterdir()) == {red, blue}


def request(worker, action, **options):
    worker.pipe.send_bytes(json.dumps(dict(action=action, **options)).encode())
    progress = []
    while True:
        assert worker.pipe.poll(15), "Creation worker did not respond"
        reply = json.loads(worker.pipe.recv_bytes())
        if "progress" not in reply:
            assert not reply.get("pixels")
            return reply, progress
        progress.append(reply["progress"])


def test_creation_worker_preserves_open_edits_redo_and_recovery(tmp_path, source):
    original = source.read_bytes()
    empty = tmp_path / "empty.pdf"
    created = tmp_path / "from-image.pdf"
    edited = tmp_path / "edited.pdf"
    picture = scan(tmp_path / "input.png")
    with closing(DocumentWorker()) as worker:
        reply, progress = request(worker, "create", path=str(empty), blank=BLANK)
        assert reply["data"] == dict(path=str(empty), count=3)
        assert progress[0] == [0, 3] and progress[-1] == [3, 3]
        assert len(PdfReader(empty, strict=True).pages) == 3
        assert request(worker, "open", path=str(source))[0]["data"]["count"] == 3
        clean_output = tmp_path / "another.pdf"
        reply, _ = request(worker, "create", path=str(clean_output), images=[picture])
        assert reply["data"]["count"] == 1 and not list(tmp_path.rglob("*.dpapi"))
        for page in (0, 1):
            reply, _ = request(worker, "edit", kind="rotate", index=page, angle=90)
            assert reply["data"]["count"] == 3 and reply["data"]["revision"] == page + 1
        before = request(worker, "edit", kind="undo", index=0)[0]["data"]
        assert before["dirty"] and before["redo"]
        [file] = tmp_path.rglob("*.dpapi")
        journal = file.read_bytes()
        worker.cancel.set()
        reply, _ = request(worker, "create", path=str(created), images=[picture])
        assert reply.get("error") and not created.exists()
        worker.cancel.clear()
        reply, _ = request(worker, "create", path=str(created), images=[picture, str(source)])
        assert reply.get("error") and not created.exists()
        reply, progress = request(worker, "create", path=str(created), images=[picture, picture])
        assert reply["data"] == dict(path=str(created), count=2)
        assert progress[0] == [0, 2] and progress[-1] == [2, 2]
        assert file.read_bytes() == journal
        after = request(worker, "edit", kind="redo", index=0)[0]["data"]
        assert after["revision"] == before["revision"] + 1
        assert request(worker, "save", path=str(edited))[0]["data"]["dirty"] is False
    assert len(PdfReader(created, strict=True).pages) == 2
    pages = PdfReader(edited, strict=True).pages
    assert [p.rotation for p in pages] == [90, 90, 0]
    assert "Field report 2" in pages[1].extract_text()
    assert source.read_bytes() == original
