"""Pre-render the default Reader and Editor glyphs from the packaged Lucide SVGs."""

import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer


def requests():
    yield "file-text", "#0c9187", 48
    yield "file-text", "#08796f", 52
    yield "x", "#dce7ef", 16
    for name in "folder-open save printer files moon pen-line book-open plus".split():
        yield name, "#ffffff", 20
    for name in (
        "plus panel-left book-open chevron-left chevron-right minus maximize move-vertical "
        "contrast highlighter chevron-down search undo-2 redo-2 languages volume-2 file-text "
        "rotate-cw rotate-ccw files replace image scan-text file-output sticky-note "
        "presentation pen-line"
    ).split():
        yield name, "#23364a", 20


def render(folder, name, color, size):
    svg = (folder / (name + ".svg")).read_text(encoding="utf8").replace("currentColor", color)
    renderer = QSvgRenderer(svg.encode())
    if not renderer.isValid():
        raise ValueError(f"Invalid icon: {name}")
    image = QImage(size * 3, size * 3, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    image.setDotsPerMeterX(3780)
    image.setDotsPerMeterY(3780)
    painter = QPainter(image)
    try:
        renderer.render(painter)
    finally:
        painter.end()
    data = QByteArray()
    buf = QBuffer(data)
    if not buf.open(QIODevice.OpenModeFlag.WriteOnly) or not image.save(buf, "PNG"):
        raise ValueError(f"Cannot encode icon: {name}")
    buf.close()
    return bytes(data)


def build(folder):
    entries = {
        f"{size}/{color}/{name}": render(folder, name, color, size)
        for name, color, size in requests()
    }
    data = bytearray(b"XPI1")
    if len(entries) > 256:
        raise ValueError("Too many startup icons")
    for name, png in sorted(entries.items()):
        key = name.encode("ascii")
        data.append(len(key))
        data.extend(len(png).to_bytes(2, "big"))
        data.extend(key)
        data.extend(png)
    if len(data) > 256 * 1024:
        raise ValueError("Startup icons exceed the Reader cache file limit")
    with (folder / "startup.bin").open("xb") as out:
        out.write(data)


if __name__ == "__main__":
    build(Path(sys.argv[1]))
