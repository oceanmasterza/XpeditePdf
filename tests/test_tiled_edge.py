"""Failure paths must preserve every input and leave no partial tiled scan PDF."""

from struct import pack_into, unpack_from
from threading import Event

import pytest
from PIL import Image

from core import tiff_import
from core.creation import create
from tests.test_creation_edge import clean, produce
from tests.tile_samples import tiled


def _fields(data, last=False):
    directory = unpack_from("<I", data, 4)[0]
    while True:
        n = unpack_from("<H", data, directory)[0]
        end = directory + 2 + 12 * n
        following = unpack_from("<I", data, end)[0]
        if not last or not following:
            return {unpack_from("<H", data, p)[0]: p for p in range(directory + 2, end, 12)}
        directory = following


def _last(data, entry):
    count, start = unpack_from("<II", data, entry + 4)
    return start + (count - 1) * 4 if count > 1 else entry + 8


def _reject(tmp_path, data):
    path, out = tmp_path / "Tiles.tif", tmp_path / "Book.pdf"
    path.write_bytes(data)
    with pytest.raises(ValueError):
        produce(out, images=[str(path)])
    assert path.read_bytes() == data
    clean(out)


@pytest.mark.parametrize(
    "fault",
    [
        "mixed",
        "no-width",
        "nonstandard",
        "empty",
        "incomplete-grid",
        "missing-count",
        "truncated",
        "partial-edge",
        "separate",
        "huge",
        "out-of-range",
        "subimage",
    ],
)
def test_invalid_second_grid(tmp_path, fault):
    with Image.new("RGB", (65, 49), "blue") as im:
        data = bytearray(tiled([im, im]))
    fields = _fields(data, last=True)
    if fault in ("mixed", "subimage"):
        pack_into("<H", data, fields[296], 278 if fault == "mixed" else 330)
    elif fault == "no-width":
        pack_into("<H", data, fields[322], 65000)
    elif fault in ("nonstandard", "empty", "huge"):
        pack_into(
            "<I", data, fields[322] + 8, {"nonstandard": 31, "empty": 0, "huge": 65536}[fault]
        )
    elif fault in ("incomplete-grid", "missing-count"):
        pack_into("<I", data, fields[324 if fault == "incomplete-grid" else 325] + 4, 11)
    elif fault == "truncated":
        data.pop()
    elif fault == "partial-edge":
        # A 1 x 1 edge still needs an entire encoded tile.
        pack_into("<I", data, _last(data, fields[325]), 3)
    elif fault == "separate":
        pack_into("<H", data, fields[284] + 8, 2)
    else:
        pack_into("<I", data, _last(data, fields[324]), len(data) + 2)
    _reject(tmp_path, data)


@pytest.mark.parametrize(
    "codec", ["group4", "tiff_lzw", "packbits", "tiff_deflate", "tiff_adobe_deflate"]
)
def test_damaged_compressed_edge_tile(tmp_path, codec):
    with Image.new("1" if codec == "group4" else "L", (65, 49), "white") as im:
        data = bytearray(tiled([im, im], codec=codec))
    field = _last(data, _fields(data, last=True)[325])
    length = unpack_from("<I", data, field)[0]
    pack_into("<I", data, field, length - 2)
    _reject(tmp_path, data)


@pytest.mark.parametrize("codec", ["group4", "tiff_lzw", "packbits", "tiff_deflate"])
def test_complete_stream_for_too_few_rows(tmp_path, codec):
    # Keep valid compression markers but claim twice as many rows.
    with Image.new("1" if codec == "group4" else "L", (32, 16), "white") as im:
        data = bytearray(tiled(im, codec=codec))
    fields = _fields(data)
    for tag in (257, 323):
        pack_into("<I", data, fields[tag] + 8, 32)
    _reject(tmp_path, data)


@pytest.mark.parametrize("tag", [322, 323, 324, 325])
def test_huge_descriptor_array_rejected_before_pillow(monkeypatch, tag):
    with Image.new("L", (32, 32)) as im:
        data = bytearray(tiled(im))
    pack_into("<I", data, _fields(data)[tag] + 4, 1_000_000)
    monkeypatch.setattr(Image, "open", lambda *_a, **_kw: pytest.fail("Pillow reached"))
    with pytest.raises(ValueError, match="TIFF tile"):
        tiff_import.inspect(bytes(data), Event(), max_pages=1000, max_pixels=50_000_000)


def test_repeated_payload_cannot_amplify_compressed_work(tmp_path):
    with Image.new("L", (128, 128), 77) as im:
        data = bytearray(tiled(im, codec="packbits"))
    fields = _fields(data)
    for tag, value in ((324, 8), (325, len(data) - 8)):
        count, start = unpack_from("<II", data, fields[tag] + 4)
        for i in range(count):
            pack_into("<I", data, start + 4 * i, value)
    with pytest.raises(ValueError, match="file size"):
        tiff_import.inspect(bytes(data), Event(), max_pages=1000, max_pixels=50_000_000)
    _reject(tmp_path, data)


def test_budget_charges_padding_including_repeated_inputs(tmp_path):
    path, out = tmp_path / "Padded.tiff", tmp_path / "Padded.pdf"
    with Image.new("L", (33, 49), 88) as im:
        data = tiled(im, tile=(1024, 1024), codec="tiff_deflate")
    path.write_bytes(data)
    with pytest.raises(ValueError, match="padding"):
        tiff_import.inspect(data, Event(), max_pages=1, max_pixels=1024**2 - 1)
    with pytest.raises(ValueError, match="600"):
        produce(out, lambda *_: pytest.fail("Must reject before decode"), images=[str(path)] * 573)
    clean(out)


def test_cancel_while_validating_tiled_payload(tmp_path, monkeypatch):
    path, out = tmp_path / "Tiles.tif", tmp_path / "Book.pdf"
    with Image.new("L", (65, 49), 72) as im:
        data = tiled(im, codec="tiff_deflate")
    path.write_bytes(data)
    cancel = Event()
    check = tiff_import._complete_deflate
    calls = 0

    def stop(*args):
        nonlocal calls
        calls += 1
        if calls == 3:
            cancel.set()
        return check(*args)

    monkeypatch.setattr(tiff_import, "_complete_deflate", stop)
    with pytest.raises(InterruptedError):
        create(str(out), cancel, lambda *_: None, images=[str(path)])
    assert path.read_bytes() == data and calls == 3
    clean(out)
