"""Independent integrity checks for the TIFF branch of ordered PDF creation."""

import os
import struct
from contextlib import closing
from io import BytesIO
from random import Random
from threading import Event

import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageCms
from pypdf import PdfReader

from core.creation import create
from core.worker import DocumentWorker
from tests.test_creation_edge import clean, produce, request, scan


def sheets(*, mode="RGB", codec="raw", count=2):
    # Both frames fill their bounds. Their colours and aspect ratios differ.
    color = {"RGB": "blue", "I;16": 12345, "CMYK": (50, 10, 40, 90), "RGBA": (0, 0, 220, 120)}
    data = BytesIO()
    with (
        Image.new("RGB", (48, 36), "red") as first,
        Image.new(mode, (36, 48), color[mode]) as later,
    ):
        first.save(
            data,
            format="TIFF",
            compression=codec,
            save_all=True,
            append_images=[later] * (count - 1),
            dpi=(72, 72),
            tiffinfo={274: 1},
        )
    return data.getvalue()


def final_directory(data):
    """Locate the second directory in our generated little-endian two-frame fixtures."""
    assert data[:4] == b"II*\0"
    first = struct.unpack_from("<I", data, 4)[0]
    total = struct.unpack_from("<H", data, first)[0]
    second = struct.unpack_from("<I", data, first + 2 + 12 * total)[0]
    count = struct.unpack_from("<H", data, second)[0]
    entries = range(second + 2, second + 2 + 12 * count, 12)
    fields = {struct.unpack_from("<H", data, offset)[0]: offset + 8 for offset in entries}
    return second, fields, second + 2 + 12 * count


def damaged(case):
    if case in {"I;16", "CMYK", "RGBA"}:
        return sheets(mode=case)
    data = bytearray(sheets())
    second, fields, link = final_directory(data)
    if case == "lost-directory":
        return data[:second]
    if case == "partial-directory":
        return data[: second + 26]
    if case == "partial-strip":
        start = struct.unpack_from("<I", data, fields[273])[0]
        return data[: start + 500]
    if case == "short-count":
        struct.pack_into("<I", data, fields[279], 1)
    elif case == "rgb-16":
        # Same strip length, twice as many bits per sample and half the width.
        # Pillow still identifies this frame as RGB after reducing precision.
        offset = struct.unpack_from("<I", data, fields[258])[0]
        struct.pack_into("<HHH", data, offset, 16, 16, 16)
        struct.pack_into("<I", data, fields[256], 18)
    elif case == "missing-strip":
        struct.pack_into("<I", data, fields[273], len(data) + 50)
    elif case == "orientation":
        struct.pack_into("<H", data, fields[274], 9)
    elif case == "repeated-directory":
        struct.pack_into("<I", data, link, second)
    elif case == "over-pixel-limit":
        # Avoid allocating a large bitmap just to check the frame limit.
        struct.pack_into("<I", data, fields[256], 10001)
        struct.pack_into("<I", data, fields[257], 5000)
    else:
        raise AssertionError(case)
    return data


def colors(path):
    with pdfium.PdfDocument(path) as doc:
        return [page.render().to_pil().convert("RGB").getpixel((8, 8)) for page in doc]


@pytest.mark.parametrize(
    "case",
    [
        "I;16",
        "rgb-16",
        "CMYK",
        "RGBA",
        "lost-directory",
        "partial-directory",
        "partial-strip",
        "short-count",
        "missing-strip",
        "orientation",
        "repeated-directory",
        "over-pixel-limit",
    ],
)
def test_invalid_final_frame_never_publishes_a_partial_document(tmp_path, case):
    first, broken, out = tmp_path / "start.png", tmp_path / "broken.tif", tmp_path / "failed.pdf"
    scan(first)
    broken.write_bytes(damaged(case))
    originals = first.read_bytes(), broken.read_bytes()
    with pytest.raises(ValueError):
        produce(out, images=[str(first), str(broken)])
    assert (first.read_bytes(), broken.read_bytes()) == originals
    assert set(tmp_path.iterdir()) == {first, broken}


@pytest.mark.parametrize("codec", ["tiff_deflate", "tiff_lzw", "packbits"])
def test_truncated_compressed_final_directory_is_not_treated_as_end_of_input(tmp_path, codec):
    path, out = tmp_path / "damaged.tiff", tmp_path / "partial.pdf"
    raw = sheets(codec=codec)
    _, _, link = final_directory(raw)
    path.write_bytes(raw[: link + 2])
    with pytest.raises(ValueError):
        produce(out, images=[str(path)])
    clean(out)


@pytest.mark.parametrize("codec", ["group4", "tiff_deflate", "tiff_lzw", "packbits"])
def test_short_compressed_final_strip_with_intact_directories(tmp_path, codec):
    path, out = tmp_path / "incomplete.tif", tmp_path / "partial.pdf"
    if codec == "group4":
        packet = BytesIO()
        with Image.new("1", (100, 140), 1) as cover, Image.new("1", (144, 123), 0) as page:
            for i in range(12):
                page.paste(1, (8, 5 + i * 10, 96 + 3 * i, 10 + i * 10))
            cover.save(packet, "TIFF", compression=codec, save_all=True, append_images=[page])
        data = bytearray(packet.getvalue())
    else:
        data = bytearray(sheets(codec=codec))
    _, fields, _ = final_directory(data)
    length = struct.unpack_from("<I", data, fields[279])[0]
    struct.pack_into("<I", data, fields[279], length // 2 if codec == "group4" else length - 1)
    path.write_bytes(data)
    with pytest.raises(ValueError):
        produce(out, images=[str(path)])
    assert path.read_bytes() == data
    clean(out)


@pytest.mark.parametrize("codec", ["raw", "group4", "tiff_deflate", "tiff_lzw", "packbits"])
def test_rotated_four_strip_page_preserves_the_last_partial_strip(tmp_path, codec):
    path, out = tmp_path / "strip.tif", tmp_path / "upright.pdf"
    mode = "1" if codec == "group4" else "RGB"
    stride = 16 if mode == "1" else 3 * 128
    pixels = Random(891).randbytes(stride * 101)
    with Image.frombytes(mode, (128, 101), pixels) as page:
        page.save(path, "TIFF", compression=codec, tiffinfo={274: 6, 278: 29}, dpi=(72, 72))
        expected = page.transpose(Image.Transpose.ROTATE_270).convert("RGB")
    with Image.open(path) as check:
        assert len(check.tag_v2[279]) == 4
    produce(out, images=[str(path)])
    image = PdfReader(out, strict=True).pages[0].images[0].image.convert("RGB")
    assert image.size == expected.size and image.tobytes() == expected.tobytes()
    with pdfium.PdfDocument(out) as doc:
        rendered = doc[0].render().to_pil().convert("RGB")
        assert rendered.size == expected.size
        assert rendered.tobytes() == expected.tobytes()


@pytest.mark.parametrize("codec", ["group4", "tiff_lzw", "tiff_deflate"])
def test_odd_width_white_is_zero_and_horizontal_prediction(tmp_path, codec):
    path, out = tmp_path / "odd-width.tif", tmp_path / "odd-width.pdf"
    mode = "1" if codec == "group4" else "L"
    tags = {262: 0, 274: 6, 278: 23}
    if mode == "L":
        tags[317] = 2
    with Image.new(mode, (143, 95), "white") as frame:
        frame.paste("black", (5, 5, 37, 87))
        frame.paste("black", (119, 8, 142, 22))
        frame.save(path, "TIFF", compression=codec, tiffinfo=tags, dpi=(72, 72))
        expected = frame.transpose(Image.Transpose.ROTATE_270).convert("RGB")
    with Image.open(path) as probe:
        assert all(probe.tag_v2[key] == value for key, value in tags.items())
    produce(out, images=[str(path)])
    with pdfium.PdfDocument(out) as doc:
        actual = doc[0].render().to_pil().convert("RGB")
        assert actual.size == expected.size and actual.tobytes() == expected.tobytes()


@pytest.mark.parametrize(
    "tags",
    [
        {254: 1},  # Reduced image
        {254: 4},  # Mask
        {255: 2},  # Legacy thumbnail
        {317: 4},  # Invalid predictor
        {282: 144},  # Missing vertical resolution
        {282: 0, 283: 100, 296: 2},
        {282: 2, 283: 1, 296: 1},  # Only the non-square pixel ratio is known
    ],
)
def test_unsupported_frame_metadata_is_not_silently_discarded(tmp_path, tags):
    path, out = tmp_path / "metadata.tif", tmp_path / "discarded.pdf"
    with Image.new("RGB", (48, 36), "red") as frame:
        frame.save(path, "TIFF", compression="raw", tiffinfo=tags)
    with pytest.raises(ValueError):
        produce(out, images=[str(path)])
    clean(out)


def test_embedded_colour_profile_requires_supported_conversion(tmp_path):
    path, out = tmp_path / "profile.tif", tmp_path / "untagged.pdf"
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    with Image.new("RGB", (48, 36), "red") as image:
        image.save(path, "TIFF", icc_profile=profile)
    with Image.open(path) as check:
        assert check.tag_v2[34675] == profile
    with pytest.raises(ValueError, match="profile"):
        produce(out, images=[str(path)])
    clean(out)


def test_matching_digests_do_not_exempt_a_misnamed_multiframe_input(tmp_path):
    good, bad = tmp_path / "real.TIFF", tmp_path / "misnamed.jpg"
    good.write_bytes(sheets())
    bad.write_bytes(good.read_bytes())
    out = tmp_path / "wrong.pdf"
    for files in ([good, bad], [bad, good]):
        with pytest.raises(ValueError):
            produce(out, images=list(map(str, files)))
        clean(out)


def test_order_expands_each_occurrence_and_publishes_distinct_pages(tmp_path):
    out = tmp_path / "collection.pdf"
    red_blue, second = tmp_path / "文書.TIF", tmp_path / "copy.tiff"
    red_blue.write_bytes(sheets(codec="tiff_lzw"))
    second.write_bytes(red_blue.read_bytes())
    green = tmp_path / "green.png"
    yellow = tmp_path / "yellow.jpg"
    scan(green, color="green")
    scan(yellow, fmt="JPEG", color="yellow")
    files = [green, red_blue, yellow, second, red_blue]
    originals = {p: p.read_bytes() for p in files}
    calls = []

    def progress(n, total):
        assert not out.exists()
        calls.append((n, total))

    result = produce(out, progress, images=list(map(str, files)))
    assert result == dict(path=str(out), count=8)
    assert calls == [(n, 8) for n in range(9)]
    reader = PdfReader(out, strict=True)
    assert len({p.indirect_reference.idnum for p in reader.pages}) == 8
    red, blue = (255, 0, 0), (0, 0, 255)
    expected = [(0, 128, 0), red, blue, (255, 255, 0), red, blue, red, blue]
    for actual, reference in zip(colors(out), expected, strict=True):
        assert actual == pytest.approx(reference, abs=1)
    assert all(path.read_bytes() == original for path, original in originals.items())


@pytest.mark.parametrize("stop", [0, 1, 3, 4])
def test_cancel_between_frames_or_during_repeat(tmp_path, stop):
    path, out = tmp_path / "book.tif", tmp_path / "partial.pdf"
    raw = sheets(codec="tiff_deflate")
    path.write_bytes(raw)
    cancel = Event()

    def progress(n, total):
        assert total == 4 and not out.exists() and n <= stop
        if n == stop:
            cancel.set()

    with pytest.raises(InterruptedError):
        create(str(out), cancel, progress, images=[str(path)] * 2)
    assert cancel.is_set() and path.read_bytes() == raw
    clean(out)


def test_repeated_tiff_rechecked_before_publication(tmp_path):
    path, out = tmp_path / "scans.tiff", tmp_path / "stale.pdf"
    raw = sheets()
    path.write_bytes(raw)
    stamp = path.stat()
    _, fields, _ = final_directory(raw)
    offset = struct.unpack_from("<I", raw, fields[273])[0]
    changed = raw[:offset] + b"\xff\xff\xff" + raw[offset + 3 :]

    def progress(n, total):
        if n == total:
            path.write_bytes(changed)
            os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))

    with pytest.raises(ValueError):
        produce(out, progress, images=[str(path)] * 2)
    assert path.read_bytes() == changed and path.stat().st_size == stamp.st_size
    clean(out)


def test_total_counts_frames_including_repeats_and_other_formats(tmp_path):
    path, out = tmp_path / "pair.tif", tmp_path / "full.pdf"
    path.write_bytes(sheets())
    extra = scan(tmp_path / "one.png")
    files = [str(path)] * 500
    with pytest.raises(ValueError, match="1,?000"):
        produce(out, images=[*files, extra])
    clean(out)
    assert produce(out, images=files)["count"] == 1000
    with pdfium.PdfDocument(out) as doc:
        assert len(doc) == 1000
        for index in (0, 499, 999):
            assert doc[index].get_size() == ((36, 48) if index % 2 else (48, 36))


def test_single_file_over_page_limit_is_not_silently_truncated(tmp_path):
    path, out = tmp_path / "too-long.tif", tmp_path / "partial.pdf"
    path.write_bytes(sheets(count=1001))
    with pytest.raises(ValueError, match="1,?000"):
        produce(out, images=[str(path)])
    clean(out)


def test_decoded_pixel_limit_counts_repeated_frame_sets_before_decode(tmp_path):
    path, out = tmp_path / "sheets.tif", tmp_path / "large.pdf"
    with Image.new("L", (1000, 601), 123) as frame:
        frame.save(path, "TIFF", compression="tiff_deflate", save_all=True, append_images=[frame])
    # Exactly 1,000 output pages. Their 601 million pixels exceed the aggregate limit.
    with pytest.raises(ValueError, match="600"):
        produce(
            out, lambda *_: pytest.fail("Expected preflight rejection"), images=[str(path)] * 500
        )
    clean(out)


@pytest.mark.parametrize(
    ("size", "n", "message"), [(64 * 1024**2 + 1, 1, "64"), (64 * 1024**2, 9, "512")]
)
def test_compressed_byte_budget_precedes_tiff_parsing(tmp_path, size, n, message):
    path, out = tmp_path / "oversized.tif", tmp_path / "unsafe.pdf"
    with path.open("wb") as data:
        data.truncate(size)
    with pytest.raises(ValueError, match=message):
        produce(out, images=[str(path)] * n)
    assert path.stat().st_size == size
    clean(out)


def test_worker_preserves_dirty_document_across_late_failure_and_success(tmp_path, source):
    path, out = tmp_path / "sequence.tif", tmp_path / "created.pdf"
    edited = tmp_path / "saved.pdf"
    original = source.read_bytes()
    with closing(DocumentWorker()) as worker:
        request(worker, "open", path=str(source))
        before = request(worker, "edit", kind="rotate", index=1, angle=90)[0]["data"]
        assert before["dirty"]
        [record] = tmp_path.rglob("*.dpapi")
        checkpoint = record.read_bytes()
        path.write_bytes(damaged("partial-strip"))
        reply, _ = request(worker, "create", path=str(out), images=[str(path)])
        assert reply.get("error") and record.read_bytes() == checkpoint
        clean(out)
        path.write_bytes(sheets(codec="packbits"))
        reply, events = request(worker, "create", path=str(out), images=[str(path)])
        assert reply["data"] == dict(path=str(out), count=2)
        assert events == [[0, 2], [1, 2], [2, 2]]
        assert record.read_bytes() == checkpoint
        state = request(worker, "save", path=str(edited))[0]["data"]
        assert not state["dirty"] and state["revision"] == before["revision"]
    assert [p.rotation for p in PdfReader(edited, strict=True).pages] == [0, 90, 0]
    assert colors(out) == [(255, 0, 0), (0, 0, 255)]
    assert source.read_bytes() == original
