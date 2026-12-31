"""Pixel and fallback invariants for packaged startup glyphs."""

import shutil

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon, QPixmapCache

from apps import theme
from tests.test_text_choice import app as app
from tools.startup_icons import build, requests


@pytest.fixture
def icons(app, tmp_path, monkeypatch):
    folder = tmp_path / "icons"
    shutil.copytree(theme.ICONS, folder)
    monkeypatch.setattr(theme, "ICONS", folder)
    QPixmapCache.clear()
    theme._startup_icons.cache_clear()
    yield folder
    QPixmapCache.clear()
    theme._startup_icons.cache_clear()


def test_startup_icons_match_vector_pixels_at_multiple_scales(icons, monkeypatch):
    build(icons)
    second = icons.parent / "repeat"
    shutil.copytree(icons, second, ignore=shutil.ignore_patterns("startup.bin"))
    build(second)
    assert (icons / "startup.bin").read_bytes() == (second / "startup.bin").read_bytes()
    vector = theme._vector

    def unexpected(*args):
        pytest.fail(f"Unexpected fallback for {args}")

    monkeypatch.setattr(theme, "_vector", unexpected)
    for name, color, size in requests():
        original = vector(name, color, size)
        original.setDevicePixelRatio(3)
        reference = QIcon(original)
        packed = theme.icon(name, color, size)
        for scale in (1.0, 1.5, 2.0, 3.0):
            box = QSize(size, size)
            a = reference.pixmap(box, scale)
            b = packed.pixmap(box, scale)
            assert a.devicePixelRatio() == b.devicePixelRatio()
            assert a.toImage() == b.toImage(), (name, color, size, scale)


@pytest.mark.parametrize(
    "payload",
    [None, b"bad", b"[]", b'{"20/#ffffff/save":"?"}', b'{"20/#ffffff/save":"00"}', b"x" * 262145],
)
def test_missing_or_invalid_cache_uses_vector_source(icons, payload):
    if payload is not None:
        (icons / "startup.bin").write_bytes(payload)
    for color in ("#ffffff", "#00cafe"):
        result = theme.icon("save", color).pixmap(QSize(20, 20), 3)
        assert result.toImage() == theme._vector("save", color, 20).toImage()


@pytest.mark.parametrize("damage", ["truncate", "duplicate", "bad_key", "wrong_size", "bad_length"])
def test_corrupt_binary_cache(icons, damage):
    build(icons)
    path = icons / "startup.bin"
    data = bytearray(path.read_bytes())
    if damage == "truncate":
        del data[-1:]
    elif damage == "duplicate":
        data.extend(data[4:])
    elif damage == "bad_key":
        data[7] = 255
    elif damage == "wrong_size":
        start = 7 + data[4]
        data[start + 16 : start + 20] = (100000).to_bytes(4, "big")
    else:
        data[5:7] = bytes(2)
    path.write_bytes(data)
    if damage == "wrong_size":
        size, color, name = data[7 : 7 + data[4]].decode().split("/")
        assert theme._raster(name, color, int(size)) is None
    else:
        assert theme._startup_icons() == {}
